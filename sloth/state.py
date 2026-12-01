"""Single-writer run records and review worktree ownership."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

from .plan import fingerprint
from .profiles import state_home


class RunBusy(ValueError):
    pass


def git(project, *args, tool='git', strip=True):
    result = subprocess.run([tool, '-C', str(project), '-c', 'core.hooksPath=/dev/null',
                             '-c', 'commit.gpgSign=false', *map(str, args)],
                            text=True, capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError(f'Git {args[0]} failed: {result.stderr.strip()}')
    return result.stdout.strip() if strip else result.stdout


def atomic_json(path, data):
    path = Path(path)
    directory = path.parent
    temporary = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=directory, prefix='.state-', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save(directory, data):
    data['updated_at'] = time.time()
    atomic_json(Path(directory) / 'state.json', data)


def load(directory):
    directory = Path(directory).resolve()
    data = json.loads((directory / 'state.json').read_text())
    if data.get('version') != 1 or Path(data.get('directory', '')).resolve() != directory:
        raise ValueError('Invalid run identity or unsupported run record')
    return data


@contextmanager
def lock(directory):
    directory = Path(directory)
    with (directory / 'lock').open('a') as stream:
        os.chmod(directory / 'lock', 0o600)
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RunBusy('Run is owned by another writer; pause it before opening another editor') from exc
        yield


def create(plan, profile_name, value, facts, config, run_id=None, mode='verified', manifest=False):
    project = plan['project'].resolve()
    tool = config['tools']['git']
    if Path(git(project, 'rev-parse', '--show-toplevel', tool=tool)).resolve() != project:
        raise ValueError('Select the root of a Git working tree')
    base = git(project, 'rev-parse', 'HEAD', tool=tool)
    pinned = fingerprint(plan)
    for name in pinned:
        if Path(name).is_absolute():
            continue
        result = subprocess.run([tool, '-C', str(project), 'show', f'{base}:{name}'], capture_output=True)
        if result.returncode or result.stdout != (project / name).read_bytes():
            raise ValueError(f'Reviewed input must be committed before running: {name}')
    identifier = run_id or uuid.uuid4().hex[:12]
    if not identifier.isalnum() or len(identifier) > 64:
        raise ValueError('Invalid run ID')
    project_key = hashlib.sha256(str(project).encode()).hexdigest()[:16]
    parent = state_home() / 'runs' / project_key
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = parent / identifier
    directory.mkdir(mode=0o700)
    work = directory / 'work'
    branch = f'sloth/{plan["change"]}/{identifier}'
    git(project, 'worktree', 'add', '-b', branch, work, base, tool=tool)
    state = {'mode': mode, 'draft_manifest': manifest, 'version': 1, 'run_id': identifier, 'directory': str(directory), 'project': str(project),
             'work': str(work), 'branch': branch, 'base': base, 'head': base,
             'change': plan['change'], 'profile_name': profile_name, 'profile': value,
             'identity': facts, 'config': config, 'pinned': pinned,
             'plan_digest': hashlib.sha256(json.dumps(pinned, sort_keys=True).encode()).hexdigest(),
             'initial_done': [task['id'] for task in plan['tasks'] if task['done']],
             'total_tasks': len(plan['tasks']),
             'completed': [], 'attempts': {}, 'phase': 'preflight', 'task': None,
             'started_at': time.time(), 'last_check': None, 'feedback': '', 'error': None}
    save(directory, state)
    return directory, state
