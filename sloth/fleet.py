"""Single-writer coordinator for dedicated, service-owned project repositories."""
import hashlib
import json
import os
from pathlib import Path
import re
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
LANES = ('laptop', 'jarlaxle', 'subscription')
# Lanes gated on an explicit availability signal the owner pushes into the fleet home.
# The laptop writes its flag over the existing SSH link; absence means unavailable.
GATED = {'laptop': 'laptop.available'}
MANUAL_LANES = ('kiro-cli',)
ALL_LANES = LANES + MANUAL_LANES
PLAN = """Explore the brief, documenting assumptions and design decisions. Propose a spec-driven
OpenSpec change named initial-project. Return JSON only with fields proposal, design, spec
(Markdown strings, spec includes ## ADDED Requirements, ### Requirement: and #### Scenario:
with WHEN/THEN), and tasks (array in topological order). Each task has title, floor (1 local
routine, 2 homelab intermediate, 3 subscription advanced), deps (earlier task IDs like 1.1),
edit (nonempty array of relative text file paths), read (array of input paths), check (argv for
a meaningful behavioral acceptance test in an isolated Ubuntu container). Task IDs follow
array order 1.1, 1.2 etc. Declare all needed inputs and parallelize independent edits.
Put objective checks in the plan, anticipate files created by predecessors."""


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
                        '.fleet-import.tmp', '.fleet-assignments.tmp', '.fleet-assignments.json', '.approved-proposal', '.approved-exploration']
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

    def gc_attempts(self):
        # Reap stale .attempts/<token> worktrees left by interrupted/failed acceptance
        # checks so a 24/7 run does not leak disk. Only worktrees git itself lists and
        # that no active attempt references are removed, through git's own worktree
        # machinery (remove + prune) so the repo metadata stays consistent; the live
        # project repos are never touched. Called on coordinator startup when active is
        # empty, so every leftover .attempts worktree qualifies.
        attempts = self.home / '.attempts'
        if not attempts.is_dir():
            return
        live = {str(attempts / a['token']) for a in self.active.values()}
        for repo in self.projects():
            entries = run(['git', 'worktree', 'list', '--porcelain'], repo).split('\n\n')
            for entry in entries:
                line = entry.splitlines()[0] if entry else ''
                if not line.startswith('worktree '):
                    continue
                path = line[len('worktree '):]
                if Path(path).parent == attempts and path not in live:
                    run(['git', 'worktree', 'remove', '--force', path], repo)
            run(['git', 'worktree', 'prune'], repo)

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
            busy = [a for a in self.active.values() if a['project'] == repo.name]
            for key, t in tasks.items():
                if lane in MANUAL_LANES:
                    eligible = assignments.get(key) == lane
                else:
                    eligible = (t['floor'] <= LANES.index(lane) + 1
                                and assignments.get(key) in (None, '', lane))
                if (not eligible or set(t['deps']).intersection(tasks)
                    or any(a['id'] == key or set(a['task']['edit']).intersection(t['read'] + t['edit'])
                           or set(t['edit']).intersection(a['task']['read']) for a in busy)):
                    continue
                candidates.append((-t['floor'], repo, key, t))
        if candidates:
            _, repo, key, t = min(candidates, key=lambda c: c[:3])
            a = dict(project=repo.name, id=key, task=t, token=uuid.uuid4().hex,
                     base=run(['git', 'rev-parse', 'HEAD'], repo),
                     feedback=self.feedback.get((repo.name, key)))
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
            raise ValueError('Attempt superseded')
        if import_checklist(repo) and attempt['id'] not in self.tasks(repo):
            raise ValueError('Imported checklist changed')
        if 'revision' in attempt and (repo / attempt['review_receipt']).read_text() != attempt['revision']:
            raise ValueError('Attempt superseded by a revised plan')

    def finish(self, lane, a, result):
        repo = self.repo(a['project'])
        wt = self.home / '.attempts' / a['token']
        wt.parent.mkdir(exist_ok=True)
        run(['git', 'worktree', 'add', '--detach', str(wt), a['base']], repo)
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
                self.commit(repo, 'Prepare dispatch review for imported checklist')
            run(['git', 'worktree', 'remove', str(wt)], repo)
            return
        if a['id'] in ('explore', 'plan') and 'question' in result:
            question = result['question']
            if not isinstance(question, str) or not question.strip():
                raise ValueError('Empty planning question')
            with self.lock:
                self.check_attempt(repo, lane, a)
                (repo / 'QUESTION.md').write_text(question)
                self.commit(repo, 'Pause planning for clarification')
            run(['git', 'worktree', 'remove', str(wt)], repo)
            return
        if a['id'] == 'explore':
            exploration = result['exploration']
            if not isinstance(exploration, str) or not exploration.strip():
                raise ValueError('Empty exploration')
            with self.lock:
                self.check_attempt(repo, lane, a)
                (repo / 'EXPLORATION.md').write_text(exploration)
                self.commit(repo, 'Record exploration for review')
            run(['git', 'worktree', 'remove', str(wt)], repo)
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
            run(['openspec', 'validate', 'initial-project', '--strict', '--no-interactive'], wt)
        else:
            files = result['files']
            if (not files and not checklist) or not set(files) <= set(a['task']['edit']):
                raise ValueError('Result outside assigned edit scope')
            for name, content in files.items():
                path = task_path(wt, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        if a['id'] != 'plan' and run(['git', 'status', '--porcelain'], wt):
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
                     os.environ['SLOTH_CHECK_IMAGE'], *a['task']['check']], wt, timeout=120)
            with self.lock:
                self.check_attempt(repo, lane, a)
                if run(['git', 'rev-parse', 'HEAD'], repo) != head:
                    continue
                if a['id'] != 'plan':
                    path = checklist or target / 'tasks.md'
                    path.write_text(TASK.sub(lambda m: m[1] + 'x' + m[3] if m[4] == a['id']
                                             else m[0], path.read_text()))
                self.commit(wt, 'Accept ' + a['id'])
                run(['git', 'merge', '--ff-only', run(['git', 'rev-parse', 'HEAD'], wt)], repo)
                run(['git', 'worktree', 'remove', str(wt)], repo)
                return
