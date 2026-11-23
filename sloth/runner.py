"""Sequential, independently verified execution of a reviewed task package."""
import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import re

from .editor import editor_args, execute, prepare_aider, prompt
from .isolation import sandbox
from .plan import TASK, baseline, check_pinned, contract, discover, task_path
from .profiles import endpoint_facts, preflight, profile, state_home
from .relay import Relay
from .state import create, git, load, lock, save


def work_plan(state):
    plan = contract(discover(state['work'], state['change'], state['config']['tools']['openspec']))
    plan['source_project'] = Path(state['project'])
    check_pinned(plan, state['pinned'])
    return plan


def changed_files(plan, state):
    tool = state['config']['tools']['git']
    tracked = git(plan['project'], 'diff', '--name-only', '-z', 'HEAD', tool=tool)
    untracked = git(plan['project'], 'ls-files', '--others', '--exclude-standard', '-z', tool=tool)
    return set(filter(None, (tracked + '\0' + untracked).split('\0')))


def allowed_diff(plan, task, state, allow_checklist=False):
    allowed = set(task['edit'])
    if allow_checklist:
        allowed.add(str(plan['tasks_path'].relative_to(plan['project'])))
    unexpected = changed_files(plan, state) - allowed
    if unexpected:
        raise ValueError('Unexpected worktree changes: ' + ', '.join(sorted(unexpected)))
    for name in task['edit']:
        task_path(plan['project'], name, True)


def check(plan, args, state, log, phase='checking'):
    state['phase'] = phase
    save(state['directory'], state)
    command = sandbox(plan['project'], runtime_paths=state['config']['runtime_paths'],
                      bwrap=state['config']['tools']['bwrap']) + ['--', *args]
    result = execute(command, log, state['profile']['timeout'])
    state['last_check'] = dict(result, argv=args, log=str(log))
    save(state['directory'], state)
    return result['exit'] if result['outcome'] == 'completed' else -1


def checkpoint(plan, task, state, attempt, manual=False):
    check_pinned(plan, state['pinned'])
    allowed_diff(plan, task, state)
    state['phase'] = 'checkpoint'
    save(state['directory'], state)
    text = plan['tasks_path'].read_text()
    count = 0
    def complete(match):
        nonlocal count
        if match[4] == task['id']:
            if match[2] != ' ':
                raise ValueError('Task checkbox changed before checkpoint')
            count += 1
            return match[1] + 'x' + match[3]
        return match[0]
    updated = TASK.sub(complete, text)
    if count != 1:
        raise ValueError('Ambiguous task completion')
    plan['tasks_path'].write_text(updated)
    tool = state['config']['tools']['git']
    git(plan['project'], 'add', '--', str(plan['tasks_path'].relative_to(plan['project'])), *task['edit'], tool=tool)
    profile_id = hashlib.sha256(json.dumps(state['identity'], sort_keys=True).encode()).hexdigest()
    provenance = (f'Sloth-Run: {state["run_id"]}\nSloth-Task: {task["id"]}\n'
                  f'Sloth-Plan: {state["plan_digest"]}\nSloth-Profile: {profile_id}\n'
                  f'Sloth-Attempt: {attempt}\nSloth-Author: {"manual" if manual else "model"}')
    git(plan['project'], '-c', 'user.name=Sloth Harness', '-c', 'user.email=sloth@localhost',
        'commit', '-m', f'{task["id"]} {task["title"]}', '-m', provenance, tool=tool)
    state['head'] = git(plan['project'], 'rev-parse', 'HEAD', tool=tool)
    state['completed'].append(task['id'])
    state.update(phase='checkpointed', feedback='', error=None)
    save(state['directory'], state)


def failure_kind(result, evidence, checked, feedback):
    if result['outcome'] in ('stopped', 'deadline'):
        return result['outcome']
    if any(item['outcome'] == 'ambiguous_endpoint_failure' for item in evidence):
        return 'ambiguous_endpoint_failure'
    if any(item.get('finish_reason') == 'length' for item in evidence):
        return 'output_budget'
    if checked:
        return 'verification_failed'
    if any(item['outcome'] == 'rejected' for item in evidence):
        return 'request_refused'
    if 'SEARCH block failed to match' in feedback or 'InvalidEditFormat' in feedback:
        return 'editor_format'
    return 'unknown_editor_failure'


def drive(directory):
    directory = Path(directory).resolve()
    with lock(directory):
        state = load(directory)
        try:
            plan = work_plan(state)
            runtime = prepare_aider(state['config'], state_home() / 'tokenizers')
            if not state.get('baseline_passed'):
                baseline(plan, lambda args: check(plan, args, state, directory / 'baseline.log', 'baseline'))
                state['baseline_passed'] = True
                save(directory, state)
            for task in plan['tasks']:
                if task['id'] in state['initial_done'] + state['completed']:
                    continue
                state['task'] = task['id']
                check_pinned(plan, state['pinned'])
                for name in task['edit']:
                    path = task_path(plan['project'], name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch(exist_ok=True)
                allowed_diff(plan, task, state)
                logs = directory / task['id']
                logs.mkdir(exist_ok=True, mode=0o700)
                while state['attempts'].get(task['id'], 0) < 3:
                    endpoint_facts(state['profile'])
                    number = state['attempts'].get(task['id'], 0) + 1
                    state['attempts'][task['id']] = number
                    state['phase'] = 'editing'
                    save(directory, state)
                    evidence = []
                    (logs / f'{number}.prompt').write_text(prompt(task, state['feedback']))
                    with tempfile.TemporaryDirectory() as temporary:
                        temporary = Path(temporary)
                        sock = temporary / 'model.sock'
                        with Relay(sock, state['profile'], evidence):
                            args = editor_args(plan, task, state['profile'], state['config'], runtime,
                                               sock, temporary, state['feedback'])
                            result = execute(args, logs / f'{number}.aider.log', state['profile']['timeout'])
                    state['editor_result'] = result
                    state['request_evidence'] = evidence
                    (logs / f'{number}.request.json').write_text(json.dumps(evidence, indent=2))
                    allowed_diff(plan, task, state)
                    checked = False
                    if result['exit'] == 0 and result['outcome'] == 'completed':
                        checked = True
                        if check(plan, task['check'], state, logs / f'{number}.check.log') == 0:
                            checkpoint(plan, task, state, number)
                            break
                    failure = logs / f'{number}.check.log'
                    if not failure.exists():
                        failure = logs / f'{number}.aider.log'
                    with failure.open('rb') as stream:
                        stream.seek(max(0, failure.stat().st_size - 2500))
                        state['feedback'] = stream.read().decode(errors='replace')
                    kind = failure_kind(result, evidence, checked, state['feedback'])
                    content = {name: hashlib.sha256((plan['project'] / name).read_bytes()).hexdigest()
                               for name in task['edit']}
                    signature = hashlib.sha256(json.dumps([content, kind,
                        re.sub(r'\s+', ' ', state['feedback']).strip()], sort_keys=True).encode()).hexdigest()
                    failures = state.setdefault('failures', {}).setdefault(task['id'], [])
                    repeated = bool(failures and failures[-1]['signature'] == signature)
                    failures.append({'attempt': number, 'kind': kind, 'signature': signature})
                    state['failure_kind'] = kind
                    state['phase'] = 'repair'
                    save(directory, state)
                    if repeated:
                        raise ValueError('Repeated identical failure with unchanged task content; manual help required')
                    if kind in ('stopped', 'deadline', 'ambiguous_endpoint_failure', 'request_refused'):
                        raise ValueError(f'Attempt paused: {kind}; inspect evidence before an explicit resume')
                else:
                    raise ValueError(f'Task {task["id"]} exhausted three attempts; inspect {logs}')
            state['task'] = None
            if check(plan, plan['contract']['final_check'], state, directory / 'integration.log', 'integration'):
                raise ValueError('Final integration failed; checkpoints are retained')
            state.update(phase='ready', error=None)
            save(directory, state)
        except (ValueError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
            state.update(resume_phase=state['phase'], phase='paused', error=str(exc) or 'Interrupted by user')
            save(directory, state)
            raise
        return state


def start(project, change, profile_name, config):
    plan = contract(discover(project, change, config['tools']['openspec']))
    value = profile(config, profile_name)
    facts = preflight(value, config, state_home())
    prepare_aider(config, state_home() / 'tokenizers')
    directory, _ = create(plan, profile_name, value, facts, config)
    print(f'Run directory: {directory}', flush=True)
    return drive(directory)
