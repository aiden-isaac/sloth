"""Read-only OpenSpec readiness and reviewed execution contracts."""
import json
import hashlib
from pathlib import Path
import re
import subprocess

SAFE_CHANGE = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]*')
TASK = re.compile(r'^([ \t]*- \[)([ xX])(\] (\d+(?:\.\d+)+)\s+([^\n]+))$', re.M)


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


def task_path(root, name, exists=False):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError(f'Invalid task path: {name!r}')
    relative = Path(name)
    if relative.is_absolute() or '..' in relative.parts or relative == Path('.'):
        raise ValueError(f'Invalid task path: {name}')
    path = root / relative
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f'Symlink task path: {name}')
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f'Task path escapes project: {name}')
    if path.exists() and not path.is_file():
        raise ValueError(f'Task path must be a regular file: {name}')
    if exists and not path.is_file():
        raise ValueError(f'Missing required task input: {name}')
    return path


def argv(value, label):
    if (not isinstance(value, list) or not value
            or not all(isinstance(arg, str) and arg and '\x00' not in arg for arg in value)):
        raise ValueError(f'{label} must be a nonempty argv of strings')
    return value


def unique_object(pairs):
    value = {}
    for key, entry in pairs:
        if key in value:
            raise ValueError(f'Duplicate JSON key: {key}')
        value[key] = entry
    return value


def contract(plan):
    root = plan['project']
    path = plan['change_root'] / 'runner.json'
    data = json.loads(path.read_text(), object_pairs_hook=unique_object)
    fields = {'version', 'planning_review', 'verify_files', 'baseline_check', 'final_check', 'tasks'}
    if not isinstance(data, dict) or set(data) != fields or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('runner.json requires version 1 and exactly the documented fields')
    review = data['planning_review']
    if (not isinstance(review, dict) or set(review) != {'planner_model', 'reviewed_by'}
            or not all(isinstance(v, str) and v.strip() for v in review.values())):
        raise ValueError('Supply planning_review planner_model and reviewed_by from the smarter planner')
    text = plan['tasks_path'].read_text()
    matches = list(TASK.finditer(text))
    ids = [match[4] for match in matches]
    if (not ids or len(ids) != len(set(ids))
            or len(re.findall(r'(?m)^\s*- \[', text)) != len(ids)):
        raise ValueError('Use unique numbered task checkboxes: - [ ] 1.1 Title')
    if not isinstance(data['tasks'], dict) or set(data['tasks']) != set(ids):
        raise ValueError('Task IDs and runner.json entries must match exactly')
    verify = data['verify_files']
    if not isinstance(verify, list) or not verify or len(verify) != len(set(map(str, verify))):
        raise ValueError('verify_files must list unique trusted verification inputs')
    protected = {task_path(root, name, True).relative_to(root) for name in verify}
    for files in plan['artifacts'].values():
        protected.update(p.relative_to(root) for p in files)
    protected.add(path.relative_to(root))
    protected.update(p.relative_to(root) for p in root.rglob('AGENTS.md') if '.git' not in p.parts)
    for name in ('baseline_check', 'final_check'):
        argv(data[name], name)
    tasks = []
    for match in matches:
        key = match[4]
        task = data['tasks'][key]
        if not isinstance(task, dict) or set(task) != {'edit', 'read', 'acceptance', 'check'}:
            raise ValueError(f'{key}: expected edit/read/acceptance/check; structural operations are unsupported')
        if not isinstance(task['acceptance'], str) or not task['acceptance'].strip():
            raise ValueError(f'{key}: behavioral acceptance criteria are required')
        normalized_paths = {}
        for field in ('edit', 'read'):
            paths = task[field]
            if not isinstance(paths, list) or (field == 'edit' and not paths):
                raise ValueError(f'{key}: {field} must be a list of paths')
            normalized = []
            for name in paths:
                p = task_path(root, name, exists=field == 'read').relative_to(root)
                if p in normalized:
                    raise ValueError(f'{key}: duplicate {field} path: {name}')
                if field == 'edit' and (p in protected or '.git' in p.parts or p.parts[0].startswith('.') or p.parts[0] == 'openspec'):
                    raise ValueError(f'{key}: protected edit path: {name}')
                if field == 'edit' and (root / p).exists() and (root / p).stat().st_nlink > 1:
                    raise ValueError(f'{key}: hard-linked editable files are unsupported: {name}')
                normalized.append(p)
            normalized_paths[field] = [str(p) for p in normalized]
        if set(normalized_paths['edit']) & set(normalized_paths['read']):
            raise ValueError(f'{key}: editable files cannot also be read-only inputs')
        argv(task['check'], f'{key} check')
        tasks.append(dict(task, **normalized_paths, id=key, title=match[5].strip(), done=match[2].lower() == 'x'))
    return dict(plan, contract=data, contract_path=path, tasks=tasks)


def instructions(root, task, source_root=None):
    source_root = Path(source_root) if source_root else root
    candidates = [*reversed(source_root.parents), root]
    for name in task['edit'] + task['read']:
        relative = Path(name)
        candidates.extend(root / parent for parent in reversed(relative.parents) if parent != Path('.'))
    found = []
    for directory in candidates:
        path = directory / 'AGENTS.md'
        if path.is_symlink():
            raise ValueError(f'Symlink project instruction: {path}')
        if path.is_file() and path not in found:
            found.append(path)
    return found


def fingerprint(plan):
    root = plan['project']
    paths = {plan['contract_path']}
    for files in plan['artifacts'].values():
        paths.update(files)
    paths.update(root / name for name in plan['contract']['verify_files'])
    for relative in ('openspec/config.yaml', 'openspec/config.yml'):
        if (root / relative).exists():
            paths.add(root / relative)
    metadata = plan['change_root'] / '.openspec.yaml'
    if metadata.exists():
        paths.add(metadata)
    all_edit = {name for task in plan['tasks'] for name in task['edit']}
    for task in plan['tasks']:
        paths.update(instructions(root, task, plan.get('source_project')))
        paths.update(root / name for name in task['read'] if name not in all_edit)
    hashes = {}
    for path in sorted(paths):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Changed or missing pinned input: {path}')
        content = path.read_bytes()
        if path == plan['tasks_path']:
            content = TASK.sub(lambda match: match[1] + ' ' + match[3], content.decode()).encode()
        key = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
        hashes[key] = hashlib.sha256(content).hexdigest()
    return hashes


def check_pinned(plan, expected):
    current = fingerprint(plan)
    changed = sorted(key for key in set(current) | set(expected) if current.get(key) != expected.get(key))
    if changed:
        raise ValueError('Reviewed inputs changed; start a new reviewed run: ' + ', '.join(changed))


def baseline(plan, execute):
    # Acceptance checks can start red; only the separately reviewed baseline gates editing.
    if execute(plan['contract']['baseline_check']) != 0:
        raise ValueError('Repository baseline failed; no editor attempt was started')

