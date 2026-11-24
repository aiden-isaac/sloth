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

from .plan import SAFE_CHANGE, task_path


def run(args, cwd, *, data=None, timeout=90, preserve=False):
    p = subprocess.run(args, cwd=cwd, input=data, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise ValueError((p.stderr or p.stdout or 'Command failed')[-1500:])
    return p.stdout if preserve else p.stdout.strip()


def write(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


CHANGE = Path('openspec/changes/initial-project')
LANES = ('laptop', 'jarlaxle', 'subscription')
PLAN = """Explore the brief, documenting assumptions and design decisions. Propose a spec-driven
OpenSpec change named initial-project. Return JSON only with fields proposal, design, spec
(Markdown strings, spec includes ## ADDED Requirements, ### Requirement: and #### Scenario:
with WHEN/THEN), and tasks (array in topological order). Each task has title, floor (1 local
routine, 2 homelab intermediate, 3 subscription advanced), deps (earlier task IDs like 1.1),
edit (nonempty array of relative text file paths), read (array of input paths), check (argv for
a meaningful behavioral acceptance test in an isolated Ubuntu container). Task IDs follow
array order 1.1, 1.2 etc. Declare all needed inputs and parallelize independent edits.
Put objective checks in the plan, anticipate files created by predecessors."""


def validate_tasks(tasks):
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
        if not set(t['deps']) <= seen or not t['edit'] or not t['check']:
            raise ValueError('Invalid dependency, edit scope or acceptance check')
        for s in t['edit'] + t['read']:
            p = Path(s)
            if p.is_absolute() or str(p) != s or s == '.' or any(x.startswith('.') for x in p.parts) or p.parts[0] in ('openspec', 'BRIEF.md', 'QUESTION.md', 'EXPLORATION.md'):
                raise ValueError('Invalid project path ' + s)
        seen.add(f'1.{i}')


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
            task_path(clone, f'openspec/changes/{change}/tasks.md', exists=True)
            reserved = [CHANGE, 'BRIEF.md', 'EXPLORATION.md', 'QUESTION.md', '.fleet-import.json',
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
        if (target / 'fleet.json').exists():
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
        revision = hashlib.sha256(json.dumps(docs).encode()).hexdigest()
        receipt = repo / ('.approved-' + stage)
        if not receipt.exists() or receipt.read_text() != revision:
            return stage, revision, docs

    def approve(self, repo, stage, revision):
        pending = self.review(repo)
        if not pending or pending[:2] != (stage, revision):
            raise ValueError('Review has changed. Reload to see the current revision.')
        (repo / ('.approved-' + stage)).write_text(revision)
        self.commit(repo, 'Approve ' + stage + ' ' + revision[:12])

    def tasks(self, repo):
        manifest = repo / CHANGE / 'fleet.json'
        if self.review(repo):
            return {}
        if not manifest.exists():
            key = 'plan' if (repo / 'EXPLORATION.md').exists() else 'explore'
            return {key: dict(title='Draft proposal' if key == 'plan' else 'Explore project', floor=3, deps=[], edit=[], read=[])}
        tasks = json.loads(manifest.read_text())
        done = (repo / CHANGE / 'tasks.md').read_text().splitlines()
        return {f'1.{i}': t for i, t in enumerate(tasks, 1)
                if f"- [x] 1.{i} {t['title']}" not in done}

    def control(self, lane, mode):
        if lane not in LANES or mode not in ('enabled', 'drain', 'offline'):
            raise ValueError('Unknown lane or mode')
        self.controls[lane] = mode
        write(self.settings, self.controls)
        if mode == 'offline':
            self.active.pop(lane, None)

    def assignments(self, repo):
        path = repo / '.fleet-assignments.json'
        return json.loads(path.read_text()) if path.exists() else {}

    def assign(self, project, task, lane):
        t = self.tasks(self.repo(project))[task]
        if lane and (lane not in LANES or LANES.index(lane) + 1 < t['floor']):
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

    def claim(self, lane):
        if self.controls.get(lane, 'enabled') != 'enabled' or lane in self.active or not self.online.get(lane):
            return
        candidates = []
        for repo in self.projects():
            if (repo / "QUESTION.md").exists():
                continue
            tasks = self.tasks(repo)
            assignments = self.assignments(repo)
            busy = [a for a in self.active.values() if a['project'] == repo.name]
            for key, t in tasks.items():
                if (t['floor'] > LANES.index(lane) + 1 or set(t['deps']).intersection(tasks)
                    or assignments.get(key) not in (None, '', lane)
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
            if receipt.exists():
                a['review_receipt'] = receipt.name
                a['revision'] = receipt.read_text()
            self.active[lane] = a
            return a

    def check_attempt(self, repo, lane, attempt):
        if self.active.get(lane) != attempt or self.review(repo):
            raise ValueError('Attempt superseded')
        if 'revision' in attempt and (repo / attempt['review_receipt']).read_text() != attempt['revision']:
            raise ValueError('Attempt superseded by a revised plan')

    def finish(self, lane, a, result):
        repo = self.repo(a['project'])
        wt = self.home / '.attempts' / a['token']
        wt.parent.mkdir(exist_ok=True)
        run(['git', 'worktree', 'add', '--detach', str(wt), a['base']], repo)
        target = wt / CHANGE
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
            if not files or not set(files) <= set(a['task']['edit']):
                raise ValueError('Result outside assigned edit scope')
            for name, content in files.items():
                path = task_path(wt, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
        if a['id'] != 'plan':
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
                    checklist = target / 'tasks.md'
                    checklist.write_text(checklist.read_text().replace('- [ ] ' + a['id'] + ' ',
                                                                        '- [x] ' + a['id'] + ' ', 1))
                self.commit(wt, 'Accept ' + a['id'])
                run(['git', 'merge', '--ff-only', run(['git', 'rev-parse', 'HEAD'], wt)], repo)
                run(['git', 'worktree', 'remove', str(wt)], repo)
                return
