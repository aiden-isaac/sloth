"""Sequential, independently verified execution of a reviewed task package."""
import hashlib
import json
from pathlib import Path
import tempfile
import subprocess
import re
import math
import time

from . import draft
from .editor import editor_args, execute, prepare_aider, prompt
from .isolation import sandbox
from .plan import TASK, baseline, check_pinned, contract, discover, task_path
from .profiles import endpoint_facts, preflight, profile, state_home
from .relay import Relay
from .state import create, git, load, lock, save
from .config import load_config
from .control import poll as poll_control
from .report import metrics


def work_plan(state):
    plan = (draft.plan(state['work']) if state.get('draft_manifest') else
            contract(discover(state['work'], state['change'], state['config']['tools']['openspec'])))
    plan['source_project'] = Path(state['project'])
    check_pinned(plan, state['pinned'])
    return plan


def changed_files(plan, state):
    tool = state['config']['tools']['git']
    tracked = git(plan['project'], 'diff', '--name-only', '-z', 'HEAD', tool=tool, strip=False)
    untracked = git(plan['project'], 'ls-files', '--others', '--exclude-standard', '-z', tool=tool, strip=False)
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
    result = execute(command, log, state['profile']['timeout'], control=lambda: poll_control(state))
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
    state['pending_commit'] = {'parent': state['head'], 'task': task['id'],
                               'tree': git(plan['project'], 'write-tree', tool=tool),
                               'provenance': provenance}
    save(state['directory'], state)
    git(plan['project'], '-c', 'user.name=Sloth Harness', '-c', 'user.email=sloth@localhost',
        'commit', '-m', f'{task["id"]} {task["title"]}', '-m', provenance, tool=tool)
    state['head'] = git(plan['project'], 'rev-parse', 'HEAD', tool=tool)
    state['completed'].append(task['id'])
    state.pop('pending_commit', None)
    state.update(phase='checkpointed', feedback='', error=None)
    save(state['directory'], state)


def reconcile(plan, state, recheck=True):
    root, tool = plan['project'], state['config']['tools']['git']
    head = git(root, 'rev-parse', 'HEAD', tool=tool)
    if git(root, 'branch', '--show-current', tool=tool) != state['branch']:
        raise ValueError('Worktree is no longer on the recorded run branch')
    pending = state.get('pending_commit')
    phase = state.get('resume_phase') if state['phase'] == 'paused' else state['phase']
    if head != state['head']:
        if not pending or phase != 'checkpoint':
            raise ValueError('Unexpected HEAD; refusing to adopt or reset unknown history')
        parent = git(root, 'rev-parse', 'HEAD^', tool=tool)
        tree = git(root, 'rev-parse', 'HEAD^{tree}', tool=tool)
        message = git(root, 'log', '-1', '--format=%B', tool=tool)
        if (parent != pending['parent'] or parent != state['head'] or tree != pending['tree']
                or pending['provenance'] not in message):
            raise ValueError('Unexpected commit does not match the durable checkpoint intent')
        state['head'] = head
        state['completed'].append(pending['task'])
        state.pop('pending_commit', None)
        state.update(phase='checkpointed', feedback='', error=None)
        save(state['directory'], state)
        phase = 'checkpointed'
    task = next((t for t in plan['tasks'] if t['id'] == state.get('task')), None)
    staged = set(filter(None, git(root, 'diff', '--cached', '--name-only', '-z', tool=tool, strip=False).split('\0')))
    if phase == 'checkpoint' and task and head == state['head']:
        checklist = str(plan['tasks_path'].relative_to(root))
        expected = git(root, 'show', f'HEAD:{checklist}', tool=tool, strip=False)
        completed = TASK.sub(lambda m: m[1] + ('x' if m[4] == task['id'] else m[2]) + m[3], expected)
        if plan['tasks_path'].read_text() not in (expected, completed):
            raise ValueError('Unexpected checklist edits during checkpoint recovery')
        if staged - set(task['edit']) - {checklist}:
            raise ValueError('Unexpected index entries during checkpoint recovery')
        if pending and git(root, 'write-tree', tool=tool) != pending['tree']:
            raise ValueError('Index differs from the durable checkpoint intent')
        git(root, 'restore', '--source=HEAD', '--staged', '--worktree', '--', checklist, tool=tool)
        state.pop('pending_commit', None)
        phase = 'checking'
    elif staged:
        raise ValueError('Unexpected staged changes; inspect the run index')
    expected_done = set(state['initial_done'] + state['completed'])
    actual_done = {m[4] for m in TASK.finditer(plan['tasks_path'].read_text()) if m[2].lower() == 'x'}
    if expected_done != actual_done:
        raise ValueError('Checklist completion differs from reviewed starting state and verified checkpoints')
    dirty = changed_files(plan, state)
    if dirty and (task is None or dirty - set(task['edit']) or phase in ('ready', 'checkpointed')):
        raise ValueError('Unexpected dirty worktree files during recovery: ' + ', '.join(sorted(dirty)))
    if recheck and task and task['id'] not in expected_done and phase == 'checking':
        allowed_diff(plan, task, state)
        if check(plan, task['check'], state, Path(state['directory']) / 'recovery.check.log') == 0:
            checkpoint(plan, task, state, state['attempts'].get(task['id'], 0))
        else:
            state.update(phase='repair', feedback='Interrupted check was rerun and failed; see recovery.check.log')
            save(state['directory'], state)
    elif recheck and phase == 'editing':
        state.update(phase='repair', feedback='Prior editor attempt was interrupted and remains counted; inspect its log.')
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


def summary(state):
    result = {name: state[name] for name in ('project', 'change', 'branch', 'base', 'head', 'work',
                                            'completed', 'initial_done', 'attempts', 'phase', 'error')}
    result['mode'] = state.get('mode', 'verified')
    if result['mode'] == 'draft':
        result['draft_results'] = state.get('draft_results', {})
    result['ready'] = state['phase'] == 'ready'
    result['last_check'] = state.get('last_check')
    result['metrics'] = metrics(state)
    (Path(state['directory']) / 'summary.json').write_text(json.dumps(result, indent=2))
    return result


def integration(plan, state):
    state['task'] = None
    number = state.get('integration_attempts', 0) + 1
    state['integration_attempts'] = number
    if check(plan, plan['contract']['final_check'], state,
             Path(state['directory']) / f'integration.{number}.log', 'integration'):
        raise ValueError('Final integration failed; checkpoints are retained')
    state.update(phase='ready', error=None)
    save(state['directory'], state)
    summary(state)


def boundary_pause(state):
    poll_control(state)
    deadline = state.get('deadline')
    if state.get('stop_requested') or state.get('pause_requested') or (deadline and time.time() >= deadline):
        reason = 'Run duration reached; set a new duration explicitly to continue' if deadline and time.time() >= deadline else 'Requested pause/stop'
        state.update(resume_phase=state['phase'], phase='paused', error=reason)
        save(state['directory'], state)
        summary(state)
        return True
    return False


def drive(directory):
    directory = Path(directory).resolve()
    with lock(directory):
        state = load(directory)
        state.update(pause_requested=False, stop_requested=False)
        try:
            if state.get('manual_pending'):
                raise ValueError('Manual handoff awaits verification; use sloth verify RUN or resume')
            plan = work_plan(state)
            unchecked = state.get('mode') == 'draft'
            if unchecked:
                if (git(plan['project'], 'rev-parse', 'HEAD') != state['head']
                        or git(plan['project'], 'branch', '--show-current') != state['branch']):
                    raise ValueError('Draft worktree history changed')
                state['error'] = None
            else:
                reconcile(plan, state)
            runtime = prepare_aider(state['config'], state_home() / 'tokenizers')
            if not unchecked and not state.get('baseline_passed'):
                baseline(plan, lambda args: check(plan, args, state, directory / 'baseline.log', 'baseline'))
                state['baseline_passed'] = True
                save(directory, state)
            for task in plan['tasks']:
                if task['id'] in state['initial_done'] + state['completed']:
                    continue
                if unchecked and task['id'] in state['attempts']:
                    continue
                if boundary_pause(state):
                    return state
                state['task'] = task['id']
                check_pinned(plan, state['pinned'])
                for name in task['edit']:
                    path = task_path(plan['project'], name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch(exist_ok=True)
                if unchecked:
                    task = dict(task, acceptance=task['acceptance'] +
                                '\nUnchecked draft: focus on implementation. Skip checks and approvals. '
                                'Never claim a test, measurement or human review occurred.')
                else:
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
                            result = execute(args, logs / f'{number}.aider.log', state['profile']['timeout'],
                                             control=lambda: poll_control(state))
                    state['editor_result'] = result
                    state['request_evidence'] = evidence
                    (logs / f'{number}.request.json').write_text(json.dumps(evidence, indent=2))
                    if unchecked:
                        state.setdefault('draft_results', {})[task['id']] = result
                        save(directory, state)
                        break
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
            if not boundary_pause(state):
                if unchecked:
                    state.update(phase='draft_finished', task=None, finished_at=state.get('finished_at', time.time()))
                    save(directory, state)
                    summary(state)
                else:
                    integration(plan, state)
        except (ValueError, OSError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
            state.update(resume_phase=state['phase'], phase='paused', error=str(exc) or 'Interrupted by user')
            save(directory, state)
            summary(state)
            raise
        return state


def set_duration(state, seconds):
    if seconds is not None:
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError('Run duration must be a positive finite number of seconds')
        state['deadline'] = time.time() + seconds
        save(state['directory'], state)


def start(project, change, profile_name, config, duration=None, unchecked=False, manifest=False):
    if manifest and not unchecked:
        raise ValueError('Draft briefs require unchecked draft mode')
    plan = draft.plan(project) if manifest else contract(discover(project, change, config['tools']['openspec']))
    value = profile(config, profile_name)
    facts = preflight(value, config, state_home())
    prepare_aider(config, state_home() / 'tokenizers')
    directory, state = create(plan, profile_name, value, facts, config,
                              mode='draft' if unchecked else 'verified', manifest=manifest)
    set_duration(state, duration)
    print(f'Run directory: {directory}', flush=True)
    return drive(directory)


def resume(directory, config=None, duration=None):
    state = load(directory)
    if state.get('manual_pending'):
        verified = verify(directory)
        if verified['phase'] == 'ready':
            return verified
        state = load(directory)
    current = config if config is not None else load_config(state['config'].get('config_file'))
    value = profile(current, state['profile_name'])
    if value != state['profile']:
        raise ValueError('Profile changed; qualify it and start a new reviewed run')
    facts = preflight(value, current, state_home())
    if facts != state['identity']:
        raise ValueError('Installed tools or served model/context changed; use a newly qualified run')
    if duration is not None:
        with lock(directory):
            state = load(directory)
            set_duration(state, duration)
    return drive(directory)


def verify(directory):
    with lock(directory):
        state = load(directory)
        if state.get('mode') == 'draft':
            raise ValueError('Unchecked drafts do not have verification checkpoints')
        state.update(pause_requested=False, stop_requested=False)
        try:
            plan = work_plan(state)
            reconcile(plan, state, recheck=False)
            expected = {task['id'] for task in plan['tasks']}
            if set(state['initial_done'] + state['completed']) != expected:
                task = next(t for t in plan['tasks'] if t['id'] not in state['initial_done'] + state['completed'])
                if state.get('task') not in (None, task['id']):
                    raise ValueError('Manual repair must follow prerequisite order')
                state['task'] = task['id']
                allowed_diff(plan, task, state)
                if check(plan, task['check'], state, Path(directory) / 'manual.check.log'):
                    raise ValueError('Manual repair did not pass its independent acceptance check')
                checkpoint(plan, task, state, state['attempts'].get(task['id'], 0), manual=True)
                state['manual_pending'] = False
                save(directory, state)
            if set(state['initial_done'] + state['completed']) == expected:
                state['manual_pending'] = False
                integration(plan, state)
            else:
                state.update(resume_phase='checkpointed', phase='paused', error='Manual repair verified; resume when ready')
                save(directory, state)
                summary(state)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            state.update(resume_phase=state['phase'], phase='paused', error=str(exc))
            save(directory, state)
            summary(state)
            raise
        return state
