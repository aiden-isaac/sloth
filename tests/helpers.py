import json
from pathlib import Path


def package(root):
    root = Path(root).resolve()
    change = root / 'openspec/changes/example'
    change.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name in ('proposal', 'design', 'specs', 'tasks'):
        p = change / ('specs/example/spec.md' if name == 'specs' else name + '.md')
        p.parent.mkdir(parents=True, exist_ok=True)
        if name == 'specs':
            p.write_text('# Spec Delta\n\n## Purpose\n\nVerify example behavior in a disposable harness integration repository.\n\n'
                         '## ADDED Requirements\n\n### Requirement: Update answer\n'
                         'The application SHALL return the required example answer.\n\n'
                         '#### Scenario: Answer is updated\n- **WHEN** the example is invoked\n'
                         '- **THEN** it returns the required answer\n')
        else:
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

