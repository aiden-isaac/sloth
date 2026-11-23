"""Linux isolation shared by trusted checks and the restricted editor."""
from pathlib import Path

from .plan import task_path


def sandbox(work, editable=(), runtime_paths=(), bwrap='bwrap'):
    work = Path(work).resolve()
    args = [bwrap, '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib', '/lib64', '--symlink', 'usr/bin', '/bin',
            '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
            '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp', '--dir', '/home/runner',
            '--setenv', 'HOME', '/home/runner', '--setenv', 'PATH', '/usr/bin',
            '--setenv', 'LANG', 'C.UTF-8', '--overlay-src', str(work), '--tmp-overlay', '/project',
            '--chdir', '/project']
    if (work / '.git').is_dir():
        args += ['--tmpfs', '/project/.git']
    elif (work / '.git').exists():
        args += ['--ro-bind', '/dev/null', '/project/.git']
    for name in editable:
        path = task_path(work, name, True)
        if path.stat().st_nlink > 1:
            raise ValueError(f'Cannot persist a hard-linked file: {name}')
        if path.relative_to(work).parts[0].startswith('.'):
            raise ValueError(f'Cannot persist protected path: {name}')
        args += ['--bind', str(path), '/project/' + str(path.relative_to(work))]
    for name in dict.fromkeys(map(str, runtime_paths)):
        path = Path(name)
        if (not path.is_absolute() or path != path.resolve() or not path.exists()
                or Path.home().is_relative_to(path)
                or any(path == parent or path.is_relative_to(parent)
                       for parent in map(Path, ('/project', '/tmp', '/proc', '/dev', '/home/runner')))):
            raise ValueError(f'Unsafe or missing runtime dependency: {name}')
        args += ['--ro-bind', str(path), str(path)]
    return args
