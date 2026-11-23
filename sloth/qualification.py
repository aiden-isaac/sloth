"""A predeclared synthetic exercise, never a planner for user projects."""
import json
from pathlib import Path
import subprocess
import uuid

from .plan import contract, discover
from .profiles import preflight, profile, qualification_path, state_home
from .runner import drive
from .state import atomic_json, create, git
from .report import metrics


def fixture(project, config):
    project.mkdir(parents=True)
    tool = config['tools']['openspec']
    subprocess.run([tool, 'init', '--tools', 'none', '--no-animation', str(project)],
                   check=True, capture_output=True, text=True, timeout=30)
    subprocess.run([tool, 'new', 'change', 'qualification'], cwd=project,
                   check=True, capture_output=True, text=True, timeout=30)
    change = project / 'openspec/changes/qualification'
    (change / 'proposal.md').write_text(
        '# Proposal\n\n## Why\nExercise verified editing and repair in a disposable project.\n\n'
        '## What Changes\n- Complete a predeclared two-stage synthetic edit.\n\n'
        '## Capabilities\n\n### New Capabilities\n- `qualification-example`: Exercise the expected final answer.\n\n'
        '### Modified Capabilities\nNone.\n\n## Impact\nOnly this disposable exercise.\n')
    (change / 'design.md').write_text('# Design\n\nUse a predeclared first-to-done correction to exercise repair feedback.\n')
    specs = change / 'specs/qualification-example'
    specs.mkdir(parents=True)
    (specs / 'spec.md').write_text(
        '# Spec Delta\n\n## Purpose\nVerify an observable final answer in a disposable synthetic coding exercise.\n\n'
        '## ADDED Requirements\n\n### Requirement: Produce the final answer\n'
        'The fixture SHALL contain done after its predeclared first stage is repaired.\n\n'
        '#### Scenario: Repair completes\n- **WHEN** the first-stage edit is corrected\n'
        '- **THEN** answer.txt contains done\n')
    (change / 'tasks.md').write_text('# Tasks\n\n- [ ] 1.1 Complete the two-stage answer exercise\n')
    (project / 'answer.txt').write_text('old\n')
    (project / 'check.py').write_text(
        'from pathlib import Path\nimport sys\n'
        'if len(sys.argv)>1 and sys.argv[1]=="baseline": raise SystemExit(0)\n'
        'value=Path("answer.txt").read_text().strip()\n'
        'if value=="first":\n'
        ' print("SYNTHETIC_STAGE1_OBSERVED: Stage 1 succeeded. Now perform stage 2: replace first with done.")\n'
        ' raise SystemExit(1)\n'
        'if value!="done": print("Expected first at stage 1, then done after independent correction feedback.")\n'
        'raise SystemExit(0 if value=="done" else 1)\n')
    data = {'version': 1, 'planning_review': {
            'planner_model': 'maintainer-authored fixed qualification fixture; no user-plan provenance claim',
            'reviewed_by': 'Sloth synthetic qualification exercise'},
            'verify_files': ['check.py'], 'baseline_check': ['python3', 'check.py', 'baseline'],
            'final_check': ['python3', 'check.py'], 'tasks': {'1.1': {
            'edit': ['answer.txt'], 'read': ['openspec/changes/qualification/specs/qualification-example/spec.md'],
            'acceptance': 'This is a predeclared synthetic two-stage exercise. On the FIRST invocation, '
                          'replace old with first in answer.txt. Do not jump directly to done. '
                          'The independent checker will intentionally reject first and return stage-2 '
                          'feedback. On the repair invocation after that feedback, replace first with done. '
                          'Edit only answer.txt; no explanations or extra files.',
            'check': ['python3', 'check.py']}}}
    (change / 'runner.json').write_text(json.dumps(data, indent=2))
    git(project, 'init', '-q', tool=config['tools']['git'])
    git(project, 'add', '.', tool=config['tools']['git'])
    git(project, '-c', 'user.name=Sloth Qualification', '-c', 'user.email=sloth@localhost',
        'commit', '-qm', 'Reviewed fixed synthetic qualification package', tool=config['tools']['git'])


def qualify(name, config):
    value = profile(config, name)
    facts = preflight(value, config, state_home(), require_qualification=False)
    record_path = qualification_path(facts)
    record_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    result = {'identity': facts, 'passed': False, 'synthetic': True,
              'scope': 'Only this edit/feedback/repair fixture; not general model correctness'}
    atomic_json(record_path, result)
    project = state_home() / 'qualification-projects' / uuid.uuid4().hex
    try:
        fixture(project, config)
        plan = contract(discover(project, 'qualification', config['tools']['openspec']))
        directory, state = create(plan, name, value, facts, config)
        result['run_directory'] = str(directory)
        print(f'Qualification run: {directory}', flush=True)
        state = drive(directory)
        first_check = directory / '1.1/1.check.log'
        if (state['phase'] != 'ready' or state['attempts'].get('1.1', 0) < 2
                or not first_check.is_file() or 'SYNTHETIC_STAGE1_OBSERVED' not in first_check.read_text()):
            raise ValueError('Qualification did not demonstrate the predeclared independent rejection and repair')
        attempts = dict(state['attempts'])
        replay = drive(directory)
        if replay['phase'] != 'ready' or replay['attempts'] != attempts:
            raise ValueError('Completed-task resume did not preserve the verified checkpoint')
        result.update(passed=True, attempts=attempts, completed_task_resume=True, metrics=metrics(replay))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        result['error'] = str(exc)
        raise
    finally:
        atomic_json(record_path, result)
    return result
