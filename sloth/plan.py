"""Read-only OpenSpec readiness and reviewed execution contracts."""
import json
from pathlib import Path
import re
import subprocess

SAFE_CHANGE = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]*')


def openspec_json(project, tool, *args):
    try:
        result = subprocess.run([tool, *args, '--json'], cwd=project, text=True,
                                capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f'OpenSpec command failed: {exc}') from exc
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f'OpenSpec returned invalid JSON: {result.stderr[-1000:]}') from exc
    if result.returncode:
        raise ValueError(f'OpenSpec refused {args[0]}: {data}')
    if not isinstance(data, dict):
        raise ValueError('OpenSpec returned an unsupported response')
    return data


def contained(root, path):
    path = Path(path)
    if not path.is_absolute():
        path = root / path
    if not path.resolve().is_relative_to(root):
        raise ValueError(f'OpenSpec path outside selected project: {path}')
    return path


def discover(project, change, tool='openspec'):
    project = Path(project).resolve()
    if not isinstance(change, str) or not SAFE_CHANGE.fullmatch(change):
        raise ValueError('Use a simple OpenSpec change name')
    context = openspec_json(project, tool, 'context')
    root = context.get('root')
    if not root or not root.get('path'):
        raise ValueError('No OpenSpec root; prepare the project with a smarter planner first')
    if Path(root['path']).resolve() != project or root.get('source') == 'store':
        raise ValueError('Only repo-local OpenSpec roots are supported; select that project root')
    status = openspec_json(project, tool, 'status', '--change', change)
    if status.get('schemaName') != 'spec-driven':
        raise ValueError('Only the spec-driven OpenSpec workflow is supported')
    home = status.get('planningHome', {})
    if home.get('kind') != 'repo' or Path(home.get('root', '')).resolve() != project:
        raise ValueError('External OpenSpec planning roots are unsupported')
    change_root = contained(project, status['changeRoot'])
    artifacts = {entry['id']: entry for entry in status.get('artifacts', [])}
    files = {}
    visiting, visited = set(), set()

    def visit(name):
        if name in visiting:
            raise ValueError(f'OpenSpec artifact dependency cycle: {name}')
        if name in visited:
            return
        visiting.add(name)
        entry = artifacts.get(name)
        if entry is None:
            raise ValueError(f'Missing required OpenSpec artifact: {name}')
        paths = status.get('artifactPaths', {}).get(name, {}).get('existingOutputPaths', [])
        if entry['status'] == 'skipped':
            if paths:
                raise ValueError(f'Skipped artifact has unexpected files: {name}')
        else:
            for dependency in entry.get('requires', []):
                visit(dependency)
            if entry['status'] != 'done' or not paths:
                raise ValueError(f'Incomplete OpenSpec artifact: {name}')
            files[name] = [contained(change_root.resolve(), p) for p in paths]
            if not all(p.is_file() for p in files[name]):
                raise ValueError(f'Missing OpenSpec output files: {name}')
        visiting.remove(name)
        visited.add(name)

    required = status.get('applyRequires', [])
    if not required:
        raise ValueError('OpenSpec workflow has no implementation prerequisites')
    for name in required:
        visit(name)
    if not files.get('tasks') or len(files['tasks']) != 1:
        raise ValueError('Expected exactly one tasks artifact')
    validation = openspec_json(project, tool, 'validate', change, '--type', 'change',
                               '--strict', '--no-interactive')
    items = validation.get('items', [])
    if not items or not all(item.get('valid') for item in items):
        raise ValueError(f'OpenSpec validation failed: {items}')
    return {'project': project, 'change': change, 'change_root': change_root,
            'artifacts': files, 'tasks_path': files['tasks'][0]}

