"""A small editable project brief for unchecked local-model runs."""
import json
import tempfile
from pathlib import Path

from .plan import task_path
from .state import atomic_json, git

MANIFEST = 'sloth-draft.json'


def plan(root, data=None):
    root = Path(root).resolve()
    path = task_path(root, MANIFEST, exists=data is None)
    if data is None:
        data = json.loads(path.read_text())
    if not isinstance(data, dict) or not isinstance(data.get('brief'), str) or not data['brief'].strip():
        raise ValueError('A draft needs a project brief')
    if not isinstance(data.get('tasks'), list) or not data['tasks']:
        raise ValueError('Add at least one draft task')
    tasks = []
    for i, entry in enumerate(data['tasks'], 1):
        if not isinstance(entry, dict) or not isinstance(entry.get('title'), str) or not entry['title'].strip():
            raise ValueError('Each draft task needs a description')
        files = entry.get('edit')
        if not isinstance(files, list) or not files:
            raise ValueError('Each draft task needs at least one editable file')
        edits = []
        for name in files:
            relative = task_path(root, name).relative_to(root)
            if (any(part.startswith('.') for part in relative.parts) or relative.parts[0] == 'openspec'
                    or relative.name == 'AGENTS.md' or str(relative) == MANIFEST):
                raise ValueError(f'Protected draft path: {name}')
            edits.append(str(relative))
        tasks.append(dict(id=f'1.{i}', title=entry['title'], acceptance=data['brief'],
                          edit=edits, read=[], done=False))
    return dict(project=root, change='draft', tasks=tasks, contract_path=path,
                tasks_path=None, change_root=root, artifacts={}, contract={'verify_files': []})


def prepare(root, brief, tasks, tool):
    root = Path(root).expanduser().resolve()
    data = dict(brief=brief, tasks=tasks)
    plan(root, data)
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError('Choose a new or empty directory for a new project')
    if any((parent / '.git').exists() for parent in root.parents):
        raise ValueError('Choose a directory outside an existing Git worktree')
    root.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent) as folder:
        staged = Path(folder) / 'project'
        staged.mkdir()
        git(staged, 'init', '-q', tool=tool)
        atomic_json(staged / MANIFEST, data)
        git(staged, 'add', '--', MANIFEST, tool=tool)
        git(staged, '-c', 'user.name=Sloth', '-c', 'user.email=sloth@localhost',
            'commit', '-qm', 'Prepare draft project brief', tool=tool)
        staged.rename(root)
    return root
