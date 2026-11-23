import json
from pathlib import Path


def package(root):
    root = Path(root).resolve()
    change = root / 'openspec/changes/example'
    change.mkdir(parents=True)
    paths = {}
    for name in ('proposal', 'design', 'specs', 'tasks'):
        p = change / (name + '.md')
        p.write_text('- [ ] 1.1 Update answer\n' if name == 'tasks' else 'Reviewed content\n')
        paths[name] = [p]
    (root / 'answer.txt').write_text('old\n')
    (root / 'check.py').write_text('raise SystemExit(0)\n')
    data = {'version': 1, 'planning_review': {'planner_model': 'external-smarter-model', 'reviewed_by': 'tester'},
            'verify_files': ['check.py'], 'baseline_check': ['python3', 'check.py'],
            'final_check': ['python3', 'check.py'],
            'tasks': {'1.1': {'edit': ['answer.txt'], 'read': [],
                              'acceptance': 'Change old to done.', 'check': ['python3', 'check.py']}}}
    (change / 'runner.json').write_text(json.dumps(data))
    return {'project': root, 'change': 'example', 'change_root': change,
            'artifacts': paths, 'tasks_path': paths['tasks'][0]}

