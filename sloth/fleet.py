"""Single-writer coordinator for dedicated, service-owned project repositories."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import uuid

from .plan import SAFE_CHANGE, TASK, task_path


def run(args, cwd, *, data=None, timeout=90, preserve=False):
    p = subprocess.run(args, cwd=cwd, input=data, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise ValueError((p.stderr or p.stdout or 'Command failed')[-1500:])
    return p.stdout if preserve else p.stdout.strip()


def write(path, data):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w') as stream:
        json.dump(data, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


CHANGE = Path('openspec/changes/initial-project')
# The whole planning path shells out to OpenSpec - `openspec new change` and `openspec
# instructions` to build the plan prompt, `openspec validate --strict` to accept the
# generated change - so the binary is nameable, for a host that installed it somewhere the
# coordinator's PATH does not reach or that keeps more than one version.
OPENSPEC = os.environ.get('SLOTH_OPENSPEC', 'openspec')
LANES = ('laptop', 'jarlaxle', 'subscription')
# Lanes gated on an explicit availability signal the owner pushes into the fleet home.
# The laptop writes its flag over the existing SSH link; absence means unavailable.
GATED = {'laptop': 'laptop.available'}
MANUAL_LANES = ('kiro-cli',)
ALL_LANES = LANES + MANUAL_LANES
ATTEMPT_CAP = 3
PLAN = """Explore the brief, documenting assumptions and design decisions. Propose a spec-driven
OpenSpec change named initial-project. Return JSON only with fields proposal, design, spec
(Markdown strings, spec includes ## ADDED Requirements, ### Requirement: and #### Scenario:
with WHEN/THEN), and tasks (array in topological order). Each task has title, floor (1 local
routine, 2 homelab intermediate, 3 subscription advanced), deps (earlier task IDs like 1.1),
edit (nonempty array of relative text file paths), read (array of input paths), check (argv for
a meaningful behavioral acceptance test). Every check runs unchanged inside the container
image {image}, with no network access and the project mounted read-only, so use only
commands and runtimes that image already provides and never install anything. Task IDs follow
array order 1.1, 1.2 etc. Declare all needed inputs and parallelize independent edits.
Put objective checks in the plan, anticipate files created by predecessors."""


def plan_prompt(image):
    return PLAN.format(image=image)


def running_commit(root=None):
    # Deployment is a checkout of this repository at an explicit commit, so the code the
    # service is actually running is readable from the package's own directory and a
    # dashboard reader can see at a glance when the deployment has drifted from the repo.
    # A tree that was hand-copied rather than checked out has no git metadata, so the sha
    # deploy/sloth-deploy recorded is the fallback.
    root = Path(root) if root else Path(__file__).resolve().parent.parent
    try:
        sha = run(['git', 'rev-parse', '--short', 'HEAD'], root, timeout=10)
        return sha + ('-dirty' if run(['git', 'status', '--porcelain'], root, timeout=10) else '')
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    try:
        return (root / '.sloth-commit').read_text().strip()[:40] or 'unknown'
    except OSError:
        return 'unknown'


def import_checklist(repo):
    meta = repo / '.fleet-import.json'
    if meta.exists():
        change = json.loads(meta.read_text())['change']
        return task_path(repo, f'openspec/changes/{change}/tasks.md', exists=True)


def checklist_items(text):
    items = {m[4]: (m[2] == ' ', m[5]) for m in TASK.finditer(text)}
    if not items or len(items) != len(re.findall(r'(?m)^\s*- \[', text)):
        raise ValueError('Expected checkboxes with unique numbered task IDs')
    return items


def stable_checklist(text):
    return TASK.sub(lambda m: m[1] + ' ' + m[3], text)


def validate_tasks(tasks, imported=False):
    seen = set()
    if not isinstance(tasks, list) or not tasks:
        raise ValueError('A project needs tasks')
    for i, t in enumerate(tasks, 1):
        if type(t['floor']) is not int or t['floor'] not in (1, 2, 3):
            raise ValueError('Unknown capability floor')
        if not isinstance(t['title'], str) or not t['title'].strip() or '\n' in t['title']:
            raise ValueError('Expected a single-line task title')
        for field in ('deps', 'read', 'edit', 'check'):
            if not isinstance(t[field], list) or not all(isinstance(s, str) and s for s in t[field]):
                raise ValueError('Invalid task field ' + field)
        if not set(t['deps']) <= seen or (not imported and not t['edit']) or not t['check']:
            raise ValueError('Invalid dependency, edit scope or acceptance check')
        for s in t['edit'] + t['read']:
            p = Path(s)
            if p.is_absolute() or str(p) != s or s == '.' or any(x.startswith('.') for x in p.parts) or p.parts[0] in ('openspec', 'BRIEF.md', 'QUESTION.md', 'EXPLORATION.md'):
                raise ValueError('Invalid project path ' + s)
        seen.add(t['id'] if imported else f'1.{i}')


class Superseded(ValueError):
    # The attempt lost its claim while it was running: the owner revoked the lane, a
    # revised plan replaced the task, or another lane took it over. That is a
    # cancellation, never a verification failure, so it must not consume an attempt.
    pass


class Fleet:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active = {}
        self.online = {}
        self.settings = self.home / 'controls.json'
        self.controls = json.loads(self.settings.read_text()) if self.settings.exists() else {}
        self.errors = {}
        self.feedback = {}
        self.cancelled = {}
        self.lane_state = {}
        self.gc_errors = {}

    def available(self, lane):
        flag = GATED.get(lane)
        return flag is None or (self.home / flag).exists()

    def repo(self, project):
        if not re.fullmatch('[a-z][a-z0-9-]{0,62}', project):
            raise ValueError('Use a lowercase project slug')
        return self.home / project

    def create(self, project, brief):
        if not brief.strip():
            raise ValueError('Enter a project brief')
        repo = self.repo(project)
        repo.mkdir()
        run(['git', 'init', '-b', 'main'], repo)
        run(['git', 'config', 'user.name', 'Sloth'], repo)
        run(['git', 'config', 'user.email', 'sloth@localhost'], repo)
        (repo / 'BRIEF.md').write_text(brief)
        self.commit(repo, 'Record project brief')

    def import_choices(self):
        sources = self.home.parent / 'imports'
        choices = {}
        for source in sources.glob('*'):
            if (not re.fullmatch('[a-z][a-z0-9-]{0,62}', source.name)
                    or self.repo(source.name).exists() or not (source / '.git').is_dir()):
                continue
            for tasks in source.glob('openspec/changes/*/tasks.md'):
                change = tasks.parent.name
                if SAFE_CHANGE.fullmatch(change) and tasks.resolve() == tasks:
                    choices[f'{source.name}/{change}'] = source
        return choices

    def import_project(self, choice):
        source = self.import_choices().get(choice)
        if not source:
            raise ValueError('Choose an available repository and OpenSpec change')
        repo = self.repo(source.name)
        change = choice.split('/')[1]
        if run(['git', 'status', '--porcelain'], source):
            raise ValueError('Commit source changes before importing')
        with tempfile.TemporaryDirectory(dir=self.home.parent) as directory:
            clone = Path(directory) / 'checkout'
            run(['git', 'clone', '--no-local', '--', str(source), str(clone)], self.home.parent)
            base = run(['git', 'rev-parse', 'HEAD'], clone)
            checklist_items(task_path(clone, f'openspec/changes/{change}/tasks.md', exists=True).read_text())
            reserved = ['.approved-dispatch', '.fleet-dispatch.json', '.fleet-dispatch.tmp', 'BRIEF.md', 'EXPLORATION.md', 'QUESTION.md', '.fleet-import.json',
                        '.fleet-import.tmp', '.fleet-assignments.tmp', '.fleet-assignments.json', '.approved-proposal', '.approved-exploration',
                        '.fleet-attempts.json', '.fleet-attempts.tmp']
            if any(os.path.lexists(clone / name) for name in reserved):
                raise ValueError('Source already uses a reserved fleet path')
            run(['git', 'switch', '--no-track', '-c', 'sloth/' + repo.name], clone)
            run(['git', 'config', 'user.name', 'Sloth'], clone)
            run(['git', 'config', 'user.email', 'sloth@localhost'], clone)
            write(clone / '.fleet-import.json', dict(change=change, base=base))
            (clone / 'BRIEF.md').write_text(f'Continue the existing OpenSpec change {change}. '
                'Inspect the source, tests, specifications and task checklist. Identify completed '
                'work and propose only the remaining work for owner review.\n')
            self.commit(clone, 'Import existing project for review')
            clone.rename(repo)

    def commit(self, repo, message):
        run(['git', 'add', '-A'], repo)
        run(['git', 'commit', '-m', message], repo)

    def review(self, repo):
        target = repo / CHANGE
        checklist = import_checklist(repo)
        if checklist:
            manifest = repo / '.fleet-dispatch.json'
            if not manifest.exists():
                return
            data = json.loads(manifest.read_text())
            source = checklist.read_text()
            ids = {t['id'] for t in data['tasks']}
            if (data['source'] != stable_checklist(source)
                    or any(todo and key not in ids for key, (todo, _) in checklist_items(source).items())):
                return
            stage = 'dispatch'
            docs = {'tasks.md': source, 'Dispatch details': json.dumps(data['tasks'], indent=2)}
        elif (target / 'fleet.json').exists():
            stage = 'proposal'
            paths = ['proposal.md', 'design.md', 'specs/project/spec.md', 'tasks.md', 'fleet.json']
            docs = {name: (target / name).read_text() for name in paths}
            # Completing an approved task only changes its checkbox.
            docs['tasks.md'] = re.sub(r'(?m)^- \[x\] ', '- [ ] ', docs['tasks.md'])
        elif (repo / 'EXPLORATION.md').exists():
            stage = 'exploration'
            docs = {'EXPLORATION.md': (repo / 'EXPLORATION.md').read_text()}
        else:
            return
        signed = docs
        if stage == 'dispatch':
            signed = dict(docs, **{'tasks.md': stable_checklist(source)})
        revision = hashlib.sha256(json.dumps(signed).encode()).hexdigest()
        receipt = repo / ('.approved-' + stage)
        if not receipt.exists() or receipt.read_text() != revision:
            return stage, hashlib.sha256(json.dumps(docs).encode()).hexdigest(), docs

    def approve(self, repo, stage, revision):
        pending = self.review(repo)
        if not pending or pending[:2] != (stage, revision):
            raise ValueError('Review has changed. Reload to see the current revision.')
        approved = revision
        if stage == 'dispatch':
            docs = dict(pending[2])
            docs['tasks.md'] = stable_checklist(docs['tasks.md'])
            approved = hashlib.sha256(json.dumps(docs).encode()).hexdigest()
        (repo / ('.approved-' + stage)).write_text(approved)
        self.commit(repo, 'Approve ' + stage + ' ' + revision[:12])

    def tasks(self, repo):
        manifest = repo / CHANGE / 'fleet.json'
        if self.review(repo):
            return {}
        checklist = import_checklist(repo)
        if checklist:
            source = checklist.read_text()
            todo = {key for key, (open_, _) in checklist_items(source).items() if open_}
            if not todo:
                return {}
            dispatch = repo / '.fleet-dispatch.json'
            if dispatch.exists():
                data = json.loads(dispatch.read_text())
                mapped = {t['id']: t for t in data['tasks']}
                if data['source'] == stable_checklist(source) and todo <= mapped.keys():
                    return {k: mapped[k] for k in mapped if k in todo}
            return {'dispatch': dict(title='Prepare dispatch review', floor=3, deps=[], edit=[], read=[])}
        if not manifest.exists():
            key = 'plan' if (repo / 'EXPLORATION.md').exists() else 'explore'
            return {key: dict(title='Draft proposal' if key == 'plan' else 'Explore project', floor=3, deps=[], edit=[], read=[])}
        tasks = json.loads(manifest.read_text())
        done = (repo / CHANGE / 'tasks.md').read_text().splitlines()
        return {f'1.{i}': t for i, t in enumerate(tasks, 1)
                if f"- [x] 1.{i} {t['title']}" not in done}

    def control(self, lane, mode):
        if lane not in ALL_LANES or mode not in ('enabled', 'drain', 'offline'):
            raise ValueError('Unknown lane or mode')
        self.controls[lane] = mode
        write(self.settings, self.controls)
        if mode == 'offline':
            self.active.pop(lane, None)

    def request_control(self, lane, mode):
        # Out-of-process control request. The laptop availability toggle drops one of
        # these over SSH so flipping availability off cleanly cancels the in-flight
        # laptop attempt (lane offline) rather than only draining future claims; the
        # running coordinator applies it on its next monitor tick via apply_requests.
        if lane not in ALL_LANES or mode not in ('enabled', 'drain', 'offline'):
            raise ValueError('Unknown lane or mode')
        pending = self.home / 'control-requests'
        pending.mkdir(exist_ok=True)
        write(pending / lane, mode)

    def apply_requests(self):
        pending = self.home / 'control-requests'
        for path in sorted(pending.glob('*')) if pending.exists() else []:
            if path.name in ALL_LANES:
                self.control(path.name, json.loads(path.read_text()))
            path.unlink()

    def assignments(self, repo):
        path = repo / '.fleet-assignments.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def assign(self, project, task, lane):
        t = self.tasks(self.repo(project))[task]
        if lane and lane not in MANUAL_LANES and (lane not in LANES or LANES.index(lane) + 1 < t['floor']):
            raise ValueError('Assignment must meet the capability floor')
        repo = self.repo(project)
        assignments = self.assignments(repo)
        if assignments.get(task, '') == lane:
            return
        assignments[task] = lane
        write(repo / '.fleet-assignments.json', assignments)
        self.commit(repo, f"Assign {task} to {lane or 'automatic dispatch'}")
        for worker, a in list(self.active.items()):
            if (a['project'], a['id']) == (project, task) and lane and worker != lane:
                del self.active[worker]

    def projects(self):
        return sorted(p for p in self.home.iterdir() if (p / 'BRIEF.md').is_file())

    def check_image(self, project):
        # Projects do not share a toolchain, so one global image can never run both a
        # Python suite and a JVM build. The per-project image lives in the operator's
        # service config, the sibling of this projects directory, which both the
        # coordinator and the `generate` child read from their own Fleet(home).
        config = self.home.parent / 'config.json'
        if config.exists():
            entry = json.loads(config.read_text()).get('projects', {}).get(project, {})
            if entry.get('check_image'):
                return entry['check_image']
        return os.environ['SLOTH_CHECK_IMAGE']

    def attempt_state(self, repo):
        path = repo / '.fleet-attempts.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def write_attempts(self, repo, state):
        path = repo / '.fleet-attempts.json'
        if state:
            write(path, state)
        elif path.exists():
            path.unlink()

    def commit_attempts(self, repo, state, message):
        self.write_attempts(repo, state)
        if run(['git', 'status', '--porcelain'], repo):
            self.commit(repo, message)

    def record_attempt(self, repo, task):
        # The attempt is recorded before it runs, mirroring the terminal harness
        # (runner.py:254-256), so a killed coordinator cannot forget that it happened.
        state = self.attempt_state(repo)
        entry = state.setdefault(task, {})
        entry['count'] = entry.get('count', 0) + 1
        self.commit_attempts(repo, state, f"Record attempt {entry['count']}/{ATTEMPT_CAP} for {task}")
        return entry['count']

    def release_attempt(self, repo, task, reason):
        # A cancellation is not the task's fault, so it hands the attempt back.
        state = self.attempt_state(repo)
        entry = state.get(task)
        if entry is None:
            return
        entry['count'] = max(0, entry.get('count', 0) - 1)
        entry['cancelled'] = reason[:500]
        self.commit_attempts(repo, state, 'Release attempt for ' + task)

    def fail_attempt(self, repo, task, kind, reason):
        state = self.attempt_state(repo)
        entry = state.setdefault(task, {})
        text = re.sub(r'\s+', ' ', reason).strip()
        signature = hashlib.sha256(json.dumps([kind, text]).encode()).hexdigest()
        # An identical failure twice in a row means another attempt would only repeat it,
        # exactly as runner.py:300-304 refuses to retry one.
        if entry.get('signature') == signature or entry.get('count', 0) >= ATTEMPT_CAP:
            entry['quarantined'] = True
        entry.update(kind=kind, reason=text[:500], signature=signature)
        self.commit_attempts(repo, state, 'Record failure for ' + task)
        return entry

    def clear_attempt(self, repo, task):
        # A completed attempt leaves no ledger entry. This never commits on its own: every
        # call site is immediately followed by the commit that records the completion (the
        # Accept commit in the attempt worktree, or the review handoff in the project
        # repo), and an extra commit here would move the project head out from under
        # finish()'s fast-forward merge.
        state = self.attempt_state(repo)
        if state.pop(task, None) is not None:
            self.write_attempts(repo, state)

    def release_quarantine(self, repo, task):
        state = self.attempt_state(repo)
        if state.pop(task, None) is not None:
            self.commit_attempts(repo, state, 'Release quarantine for ' + task)

    def workspace(self, a):
        # Every attempt - oracle or agentic - gets its own detached worktree of the
        # attempt's immutable base, created before generation rather than after it, so no
        # provider ever runs with the live project repository as its working directory.
        # Reused when it already exists, because generation runs in the `generate` child
        # and integration runs in the coordinator, each from its own Fleet instance.
        wt = self.home / '.attempts' / a['token']
        if not wt.exists():
            wt.parent.mkdir(exist_ok=True)
            run(['git', 'worktree', 'add', '--detach', str(wt), a['base']], self.repo(a['project']))
        return wt

    def clean_scratch(self, wt):
        # An agentic provider drops its own state (.codex, .kiro) into its working
        # directory, which would otherwise read as an out-of-scope edit. validate_tasks
        # already refuses any edit or read path whose first component starts with a dot,
        # so no declared work can ever live here and nothing real is discarded.
        names = run(['git', 'ls-files', '--others', '--exclude-standard', '-z'], wt, preserve=True)
        for name in {n.split('/')[0] for n in names.split('\0') if n}:
            if name.startswith('.'):
                path = wt / name
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()

    def scope_diff(self, wt, task, base):
        # The diff is what integrates, so the diff is what has to stay inside the task's
        # declared edit scope: an agent writes the bytes itself and a returned files dict
        # can name a path the harness then creates, and both must be checked the same way.
        # A stray edit raises, which makes it an ordinary task-attributable failure for the
        # attempt cap rather than something that merges because nobody looked.
        # The comparison is against the attempt's immutable base rather than the
        # worktree's current HEAD, because a trusted-tools agent can move HEAD. The
        # prompt forbids git, but `--trust-all-tools` and `workspace-write` both allow it,
        # and against HEAD an agent that committed its own work would show an empty diff
        # and have whatever it wrote replayed by the rebase below unexamined.
        self.clean_scratch(wt)
        run(['git', 'add', '-A'], wt)
        listing = run(['git', 'diff', '--cached', '--name-only', '--no-renames', '-z', base],
                      wt, preserve=True)
        changed = {name for name in listing.split('\0') if name}
        stray = sorted(changed - set(task['edit']))
        if stray:
            raise ValueError('Edit outside declared scope: ' + ', '.join(stray))
        return changed

    def gc_attempts(self):
        # Reap stale .attempts/<token> worktrees left by interrupted/failed acceptance
        # checks so a 24/7 run reclaims them rather than accumulating them. Only worktrees git itself lists and
        # that no active attempt references are removed, through git's own worktree
        # machinery (remove + prune) so the repo metadata stays consistent; the live
        # project repos are never touched. Runs on startup and then on a timer, so a
        # worktree kept for inspection survives only until the next sweep. A repo whose
        # worktree metadata git cannot read is recorded and skipped: one broken project
        # must not abort the sweep for the others, nor keep the service from starting.
        attempts = self.home / '.attempts'
        if not attempts.is_dir():
            return
        live = {str(attempts / a['token']) for a in self.active.values()}
        for repo in self.projects():
            try:
                entries = run(['git', 'worktree', 'list', '--porcelain'], repo).split('\n\n')
                for entry in entries:
                    line = entry.splitlines()[0] if entry else ''
                    if not line.startswith('worktree '):
                        continue
                    path = line[len('worktree '):]
                    if Path(path).parent == attempts and path not in live:
                        run(['git', 'worktree', 'remove', '--force', path], repo)
                run(['git', 'worktree', 'prune'], repo)
                self.gc_errors.pop(repo.name, None)
            except (ValueError, OSError) as exc:
                self.gc_errors[repo.name] = str(exc)[-500:]

    def claim(self, lane):
        if (self.controls.get(lane, 'enabled') != 'enabled' or lane in self.active
                or not self.online.get(lane) or not self.available(lane)):
            return
        candidates = []
        for repo in self.projects():
            if (repo / "QUESTION.md").exists():
                continue
            tasks = self.tasks(repo)
            assignments = self.assignments(repo)
            ledger = self.attempt_state(repo)
            busy = [a for a in self.active.values() if a['project'] == repo.name]
            for key, t in tasks.items():
                if lane in MANUAL_LANES:
                    eligible = assignments.get(key) == lane
                else:
                    eligible = (t['floor'] <= LANES.index(lane) + 1
                                and assignments.get(key) in (None, '', lane))
                # A quarantined task stays in tasks() so its dependents stay blocked below,
                # but no lane may claim it again until the owner releases it.
                if (not eligible or ledger.get(key, {}).get('quarantined')
                    or set(t['deps']).intersection(tasks)
                    or any(a['id'] == key or set(a['task']['edit']).intersection(t['read'] + t['edit'])
                           or set(t['edit']).intersection(a['task']['read']) for a in busy)):
                    continue
                candidates.append((-t['floor'], repo, key, t))
        if candidates:
            _, repo, key, t = min(candidates, key=lambda c: c[:3])
            a = dict(project=repo.name, id=key, task=t, token=uuid.uuid4().hex,
                     base=run(['git', 'rev-parse', 'HEAD'], repo),
                     feedback=self.feedback.get((repo.name, key)))
            a['attempt'] = self.record_attempt(repo, key)
            receipt = repo / ('.approved-exploration' if key == 'plan' else '.approved-proposal')
            if key != 'dispatch' and import_checklist(repo):
                receipt = repo / '.approved-dispatch'
            if receipt.exists():
                a['review_receipt'] = receipt.name
                a['revision'] = receipt.read_text()
            self.active[lane] = a
            return a

    def check_attempt(self, repo, lane, attempt):
        if self.active.get(lane) != attempt or self.review(repo):
            raise Superseded('Attempt superseded')
        if import_checklist(repo) and attempt['id'] not in self.tasks(repo):
            raise Superseded('Imported checklist changed')
        if 'revision' in attempt and (repo / attempt['review_receipt']).read_text() != attempt['revision']:
            raise Superseded('Attempt superseded by a revised plan')

    def finish(self, lane, a, result):
        repo = self.repo(a['project'])
        wt = self.workspace(a)
        target = wt / CHANGE
        checklist = import_checklist(wt)
        if a['id'] == 'dispatch':
            source = checklist.read_text()
            items = checklist_items(source)
            todo = {k for k, (open_, _) in items.items() if open_}
            tasks = result['tasks']
            if len(tasks) != len(todo) or {t['id'] for t in tasks} != todo:
                raise ValueError('Dispatch must cover each unchecked original ID exactly once')
            for t in tasks:
                if not isinstance(t.get('evidence'), str) or not t['evidence'].strip():
                    raise ValueError('Include evidence or verification gaps for ' + t['id'])
                t['title'] = items[t['id']][1]
            validate_tasks(tasks, imported=True)
            with self.lock:
                self.check_attempt(repo, lane, a)
                if import_checklist(repo).read_text() != source:
                    raise ValueError('Checklist changed while preparing review')
                write(repo / '.fleet-dispatch.json', dict(source=stable_checklist(source), tasks=tasks))
                self.clear_attempt(repo, a['id'])
                self.commit(repo, 'Prepare dispatch review for imported checklist')
            run(['git', 'worktree', 'remove', '--force', str(wt)], repo)
            return
        if a['id'] in ('explore', 'plan') and 'question' in result:
            question = result['question']
            if not isinstance(question, str) or not question.strip():
                raise ValueError('Empty planning question')
            with self.lock:
                self.check_attempt(repo, lane, a)
                (repo / 'QUESTION.md').write_text(question)
                self.clear_attempt(repo, a['id'])
                self.commit(repo, 'Pause planning for clarification')
            run(['git', 'worktree', 'remove', '--force', str(wt)], repo)
            return
        if a['id'] == 'explore':
            exploration = result['exploration']
            if not isinstance(exploration, str) or not exploration.strip():
                raise ValueError('Empty exploration')
            with self.lock:
                self.check_attempt(repo, lane, a)
                (repo / 'EXPLORATION.md').write_text(exploration)
                self.clear_attempt(repo, a['id'])
                self.commit(repo, 'Record exploration for review')
            run(['git', 'worktree', 'remove', '--force', str(wt)], repo)
            return
        if a['id'] == 'plan':
            tasks = result['tasks']
            validate_tasks(tasks)
            spec = target / 'specs/project'
            spec.mkdir(parents=True)
            (spec / 'spec.md').write_text(result['spec'])
            for name in ('proposal', 'design'):
                (target / (name + '.md')).write_text(result[name])
            (target / 'tasks.md').write_text('## Implementation\n' + ''.join(
                f"- [ ] 1.{i} {t['title']}\n" for i, t in enumerate(tasks, 1)))
            write(target / 'fleet.json', tasks)
            run([OPENSPEC, 'validate', 'initial-project', '--strict', '--no-interactive'], wt)
            self.clean_scratch(wt)
        elif 'files' in result:
            files = result['files']
            if not set(files) <= set(a['task']['edit']):
                raise ValueError('Result outside assigned edit scope')
            for name, content in files.items():
                path = task_path(wt, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        elif not result.get('edited'):
            raise ValueError('Result outside assigned edit scope')
        if a['id'] != 'plan':
            # An agentic attempt wrote into this worktree itself and an oracle attempt's
            # returned files were just written into it, so from here on both are the same
            # diff and are held to the same declared scope.
            changed = self.scope_diff(wt, a['task'], a['base'])
            # The diff is the only evidence that an attempt wrote anything at all, on
            # either half of the posture: an agentic lane reports no more than that it
            # ran, and an oracle lane can return an empty or byte-identical `files`
            # object - which the laptop schema and an imported checklist both permit.
            # Without this the acceptance check would run against the unchanged rebased
            # tree, and a check that passes there - a weak planner-invented check, or work
            # a predecessor already landed - would tick the checkbox and release the
            # dependents with nothing written. A task that declares no edit paths is
            # verification-only work from an imported checklist, where an empty diff is
            # the expected result.
            if a['task']['edit'] and not changed:
                raise ValueError('Model wrote nothing in the declared edit scope')
            if run(['git', 'status', '--porcelain'], wt):
                self.commit(wt, 'Implement ' + a['id'])
        while True:
            with self.lock:
                self.check_attempt(repo, lane, a)
                head = run(['git', 'rev-parse', 'HEAD'], repo)
            run(['git', 'rebase', head], wt)
            if a['id'] != 'plan':
                run(['podman', 'run', '--rm', '--network=none', '--cap-drop=all',
                     '--security-opt=no-new-privileges', '--memory=512m', '--pids-limit=128', '--timeout=120',
                     '-v', str(wt) + ':/project:ro', '-w', '/project',
                     self.check_image(a['project']), *a['task']['check']], wt, timeout=120)
            with self.lock:
                self.check_attempt(repo, lane, a)
                if run(['git', 'rev-parse', 'HEAD'], repo) != head:
                    continue
                if a['id'] != 'plan':
                    path = checklist or target / 'tasks.md'
                    path.write_text(TASK.sub(lambda m: m[1] + 'x' + m[3] if m[4] == a['id']
                                             else m[0], path.read_text()))
                self.clear_attempt(wt, a['id'])
                self.commit(wt, 'Accept ' + a['id'])
                run(['git', 'merge', '--ff-only', run(['git', 'rev-parse', 'HEAD'], wt)], repo)
                run(['git', 'worktree', 'remove', '--force', str(wt)], repo)
                return
