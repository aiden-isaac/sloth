"""Small keyboard dashboard over the same persisted headless runs."""
import curses
import hashlib
from pathlib import Path
import time
import subprocess
import sys
import shutil
import uuid
import math
import os

from . import draft
from .config import load_config
from .plan import contract, discover, openspec_json
from .profiles import endpoint_facts, profile, request, state_home
from .state import RunBusy, atomic_json, git, load
from .control import submit


HELP = 'N new project | D draft | a verified | ? keys | F config | o OpenCode | r resume | b pause | s stop'
ALL_KEYS = 'a run | o OpenCode | k qualify | r resume | v verify | b pause | s stop | t duration | d diff | l log | n run | c change | m model | p project | q quit'


def worker(project, config, arguments):
    directory = state_home() / 'launches'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    log = directory / (uuid.uuid4().hex + '.log')
    command = [sys.executable, '-m', 'sloth', '--project', str(project),
               '--config', config['config_file'], *arguments]
    with log.open('wb') as stream:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    return process, log


def runs(project):
    key = hashlib.sha256(str(Path(project).resolve()).encode()).hexdigest()[:16]
    parent = state_home() / 'runs' / key
    return sorted((p.parent for p in parent.glob('*/state.json')),
                  key=lambda p: (p / 'state.json').stat().st_mtime, reverse=True)


def tail(path):
    with Path(path).open('rb') as stream:
        stream.seek(max(0, Path(path).stat().st_size - 65536))
        return stream.read().decode(errors='replace')


def status_lines(state):
    now = time.time()
    task = state.get('task')
    activity = state.get('updated_at', now)
    if task:
        activity = max([activity, *(p.stat().st_mtime for p in (Path(state['directory']) / task).glob('*.log'))])
    check = state.get('last_check')
    if state.get('mode') == 'draft':
        failures = sum(row['exit'] != 0 or row['outcome'] != 'completed'
                       for row in state.get('draft_results', {}).values())
        progress = (f'Unchecked attempts started: {len(state["attempts"])}/'
                    f'{state["total_tasks"] - len(state["initial_done"])} | Editor failures: {failures}')
    else:
        progress = (f'Verified: {len(state["completed"]) + len(state["initial_done"])}/{state.get("total_tasks", "?")}'
                    f' | Task attempts: {state["attempts"].get(task, 0)}/3')
    return [f'Run: {state["directory"]}', f'Output: {state["work"]}', f'Branch: {state["branch"]}',
            f'Phase: {state["phase"]} | Task: {task or "-"}', progress,
            f'Elapsed: {max(0, int(state.get("finished_at", now) - state["started_at"]))}s | Last observed activity: {max(0, int(now - activity))}s ago',
            f'Last check: {check["exit"] if check else "unavailable"}',
            f'Attention: {state.get("error") or "none"}']


def paint(screen, lines, footer=HELP):
    screen.erase()
    height, width = screen.getmaxyx()
    if height < 10 or width < 45:
        lines = ['Sloth - compact view; resize for details', *lines[:max(0, height - 2)]]
        footer = 'q quit | s stop | b pause | Esc back'
    for index, line in enumerate(lines[:max(0, height - 1)]):
        try:
            screen.addnstr(index, 0, str(line).replace('\t', '    '), max(0, width - 1))
        except curses.error:
            pass
    try:
        screen.addnstr(max(0, height - 1), 0, footer, max(0, width - 1))
    except curses.error:
        pass
    screen.refresh()


def input_text(screen, initial, label='Project path (Ctrl-U clears, Esc cancels):'):
    value = str(initial)
    while True:
        paint(screen, [label, value], 'Enter select | Esc cancel')
        try:
            key = screen.get_wch()
        except curses.error:
            continue
        if key == '\x1b':
            return None
        if key in ('\n', '\r'):
            return value
        if key == '\x15':
            value = ''
        elif key in ('\x7f', '\b', curses.KEY_BACKSPACE):
            value = value[:-1]
        elif isinstance(key, str) and key.isprintable():
            value += key


def new_project(screen, project, config):
    folder = input_text(screen, str(project.parent) + '/', 'New project directory (new or empty)')
    if not folder:
        return None
    brief = input_text(screen, '', 'Describe the project and desired outcome')
    if not brief:
        return None
    tasks = []
    files = 'index.html'
    while True:
        title = input_text(screen, '', f'Task {len(tasks)+1} description (blank finishes the list)')
        if title is None:
            return None
        if not title.strip():
            break
        files = input_text(screen, files, 'Files this task may edit (comma-separated, relative to project)')
        if files is None:
            return None
        tasks.append(dict(title=title, edit=[name.strip() for name in files.split(',')]))
    if not tasks:
        raise ValueError('Add at least one task')
    paint(screen, [f'New project: {folder}', brief] +
          [f'{i}. {t["title"]} ({", ".join(t["edit"])})' for i, t in enumerate(tasks, 1)],
          'Enter creates project | any other key cancels')
    screen.timeout(-1)
    try:
        if screen.get_wch() not in ('\n', '\r'):
            return None
    finally:
        screen.timeout(100)
    return draft.prepare(folder, brief, tasks, config['tools']['git'])


def connect_profile(screen, config, selected):
    name = input_text(screen, selected or 'local', 'Profile name (existing names update that profile)')
    if not name:
        return None
    previous = config['profiles'].get(name, {})
    endpoint = input_text(screen, previous.get('endpoint', 'http://127.0.0.1:8877/v1'), 'Loaded model endpoint')
    if not endpoint:
        return None
    settings = dict(previous, endpoint=endpoint, model='discover', edit_format='diff',
                    context=2, output=1, timeout=5400)
    candidate = {'profiles': {name: settings}}
    settings.update(profile(candidate, name))  # Validate loopback before contacting the server.
    models = request(settings, '/v1/models').get('data', [])
    if len(models) != 1 or not isinstance(models[0], dict) or not models[0].get('id'):
        raise ValueError('Load exactly one model at this endpoint first')
    settings['model'] = models[0]['id']
    served = endpoint_facts(settings)['served_context']
    for field, default, label in (
            ('context', served or previous.get('context', 16384), 'Context tokens'),
            ('output', previous.get('output', min(6144, (served or 16384)//2)), 'Maximum output tokens'),
            ('timeout', previous.get('timeout', 5400), 'Attempt timeout in seconds')):
        answer = input_text(screen, default, f'{settings["model"]} | {label}')
        if answer is None:
            return None
        settings[field] = int(answer)
    value = profile(candidate, name)
    endpoint_facts(value)
    path = Path(config['config_file'])
    current = load_config(path)
    current['profiles'][name] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json(path, {key: current[key] for key in ('tools', 'profiles', 'runtime_paths')})
    return name


def load_model(screen):
    binary = input_text(screen, shutil.which('bmoe-server') or '', 'Installed BigMoeOnEdge bmoe-server path')
    if not binary:
        return None
    weights = input_text(screen, '', 'Local GGUF file (first shard for split weights)')
    if not weights:
        return None
    port = input_text(screen, '8877', 'Free loopback port')
    if port is None:
        return None
    context = input_text(screen, '32768', 'Server context in tokens')
    if context is None:
        return None
    port, context = int(port), int(context)
    binary, weights = Path(binary).expanduser().resolve(), Path(weights).expanduser().resolve()
    if (not binary.is_file() or not os.access(binary, os.X_OK) or not weights.is_file()
            or not 0 < port < 65536 or context < 2):
        raise ValueError('Supply installed executable and weight files, valid port and context')
    unit = f'sloth-bmoe-{port}'
    preset = input_text(screen, 'auto', 'Placement: auto or particle (RTX 4050 / 16 GiB laptop settings)')
    if preset is None:
        return None
    if preset not in ('auto', 'particle'):
        raise ValueError('Choose auto or particle')
    limits, engine = [], []
    if preset == 'particle':
        limits = ['-p', 'MemoryMax=7G', '-p', 'MemorySwapMax=512M']
        engine = ['--device-list', 'CUDA0', '--cache-floor-mb', '3072', '--cache-ceil-mb', '4096',
                  '--cache-type-k', 'f16', '--cache-type-v', 'f16', '--n-expert-used', '0']
    subprocess.run(['systemd-run', '--user', '--collect', '--unit', unit, *limits,
                    str(binary), '--host', '127.0.0.1', '--port', str(port), '--chat-only',
                    '--auto', '--no-think', *engine, '-c', str(context), '-m', str(weights)],
                   check=True, capture_output=True, text=True)
    return f'Loading on port {port}. Once ready use M to connect. Unit: {unit}'


def dashboard(screen, project, config):
    screen.timeout(100)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    project = Path(project).resolve()
    profile_names = sorted(config['profiles'])
    model_index = change_index = run_index = scroll = 0
    detail = None
    duration = None
    launched = []
    pending_handoff = None
    message = 'Choose autonomous execution or real OpenCode.'

    def changes():
        briefs = ['[draft brief]'] if (project / draft.MANIFEST).is_file() else []
        if not (project / 'openspec').is_dir() and briefs:
            return briefs
        try:
            return briefs + [entry['name'] for entry in openspec_json(project, config['tools']['openspec'], 'list').get('changes', [])]
        except (ValueError, OSError):
            return briefs

    change_names = changes()
    while True:
        selected_profile = profile_names[model_index % len(profile_names)] if profile_names else None
        selected_change = change_names[change_index % len(change_names)] if change_names else None
        directories = runs(project)
        directory = directories[run_index % len(directories)] if directories else None
        if pending_handoff:
            directory = pending_handoff
        try:
            state = load(directory) if directory else None
            if pending_handoff:
                from .handoff import handoff
                from .opencode import terminal_launch
                try:
                    handoff(pending_handoff, lambda work, text: terminal_launch(
                        screen, work, profile(config, selected_profile), config, text))
                except RunBusy:
                    message = 'Waiting for the task boundary before OpenCode; s stops the active attempt.'
                else:
                    message, pending_handoff = 'Returned from OpenCode; run remains paused.', None
            lines = ['Sloth', f'Project: {project}', f'Change: {selected_change or "No changes"}',
                     f'Profile: {selected_profile or "No profiles configured"} | Duration: {duration or "unlimited"}', message]
            for process, log in launched[:]:
                if process.poll() is not None:
                    if process.returncode:
                        message = f'Worker exited {process.returncode}: {tail(log)[-1500:]}'
                    elif 'qualify' in process.args:
                        message = (tail(log).strip().splitlines() or ['Qualification finished.'])[-1]
                    launched.remove((process, log))
            lines[-1] = message
            if state:
                lines.extend(status_lines(state))
            else:
                lines.append('N prepares a new draft project. D starts a draft. Use ? for all controls.')
            paint(screen, (detail[scroll:] if detail else lines))
            try:
                key = screen.get_wch()
            except curses.error:
                continue
            if key == 'q':
                return
            if key == '\x1b':
                detail, scroll = None, 0
            elif key == '?':
                detail = ['N   Prepare a new Git project, brief and task list',
                          'D   Draft selected change or brief (one unchecked attempt per task)',
                          'B   Load an installed BigMoeOnEdge server and GGUF',
                          'U   Stop a dashboard-launched model server by port',
                          'M   Connect a loaded model and set budgets',
                          'i   Inspect measured run time and token usage', 'F   Select Sloth config file', 'w   Show worktree and output files', 'W   Open output folder in the file manager',
                          *ALL_KEYS.split(' | ')]
                scroll = 0
            elif key == 'N':
                created = new_project(screen, project, config)
                if created:
                    project = created
                    change_names = changes()
                    change_index = run_index = 0
                    detail = None
                    message = 'Project prepared. Select profile (m), qualify (k), then D to draft.'
            elif key == 'B':
                message = load_model(screen) or 'Model launch cancelled.'
                detail = None
            elif key == 'U':
                port = input_text(screen, '', 'Stop dashboard-launched server on port (active inference will end)')
                if port:
                    port = int(port)
                    if not 0 < port < 65536:
                        raise ValueError('Invalid port')
                    subprocess.run(['systemctl', '--user', 'stop', f'sloth-bmoe-{port}.service'],
                                   check=True, capture_output=True, text=True)
                    message, detail = f'Stopped model server on port {port}.', None
            elif key == 'M':
                name = connect_profile(screen, config, selected_profile)
                if name:
                    config = load_config(config['config_file'])
                    profile_names = sorted(config['profiles'])
                    model_index = profile_names.index(name)
                    message = f'Profile {name} saved. Press k to qualify.'
                    detail = None
            elif key == 'F':
                path = input_text(screen, config['config_file'], 'Sloth profile/config JSON file')
                if path:
                    path = Path(path).expanduser()
                    if not path.is_file():
                        raise ValueError('Configuration file does not exist')
                    config = load_config(path)
                    profile_names = sorted(config['profiles'])
                    change_names = changes()
                    model_index = change_index = 0
                    detail = None
            elif key == 'i' and state:
                from .report import metrics
                report = metrics(state)
                detail = [f'Measurements: {state["directory"]}']
                for label in ('editor_attempts', 'editor_seconds', 'verification_seconds',
                              'request_seconds', 'prompt_tokens_reported', 'completion_tokens_reported'):
                    detail.append(f'{label}: {report[label] if report[label] is not None else "unavailable"}')
                scroll = 0
            elif key == 'W' and state:
                subprocess.Popen(['xdg-open', state['work']], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            elif key == 'w' and state:
                detail = [f'Output directory: {state["work"]}', f'Branch: {state["branch"]}',
                          *git(state['work'], 'status', '--short').splitlines()]
                scroll = 0
            elif key == 'm':
                model_index += 1
            elif key == 'c':
                change_index += 1
            elif key == 'n':
                run_index += 1
            elif key == 'p':
                selected = input_text(screen, project)
                if selected is not None:
                    selected = Path(selected).expanduser().resolve()
                    if not selected.is_dir():
                        raise ValueError(f'Project directory does not exist: {selected}')
                    project = selected
                    change_names = changes()
                    change_index = run_index = 0
            elif key == 't':
                value = input_text(screen, duration or '', 'Run duration in seconds; empty means unlimited:')
                if value is not None:
                    duration = float(value) if value.strip() else None
                    if duration is not None and (not math.isfinite(duration) or duration <= 0):
                        duration = None
                        raise ValueError('Duration must be positive and finite')
            elif key == 'd' and state:
                detail = git(state['work'], 'diff', '--no-ext-diff', '--no-textconv', state['base'],
                             tool=config['tools']['git'], strip=False)[-65536:].splitlines() or ['No diff']
                scroll = 0
            elif key == 'l' and state:
                candidates = list(Path(state['directory']).glob('**/*.log'))
                if not candidates:
                    raise ValueError('No retained logs yet')
                latest = max(candidates, key=lambda p: p.stat().st_mtime)
                detail, scroll = [str(latest), *tail(latest).splitlines()], 0
            elif key in (curses.KEY_DOWN, curses.KEY_NPAGE):
                scroll = min(scroll + (10 if key == curses.KEY_NPAGE else 1), max(0, len(detail or []) - 1))
            elif key in (curses.KEY_UP, curses.KEY_PPAGE):
                scroll = max(0, scroll - (10 if key == curses.KEY_PPAGE else 1))
            elif key in ('a', 'D'):
                if not selected_change or not selected_profile:
                    raise ValueError('Autonomous start requires a reviewed OpenSpec change and local model profile')
                brief = selected_change == '[draft brief]'
                if brief:
                    if key == 'a':
                        raise ValueError('Press D for a project brief; verified runs require an OpenSpec change')
                    draft.plan(project)
                else:
                    contract(discover(project, selected_change, config['tools']['openspec']))
                profile(config, selected_profile)
                arguments = ['run', 'draft' if brief else selected_change, '--profile', selected_profile]
                if key == 'D':
                    arguments.append('--draft')
                if brief:
                    arguments.append('--brief')
                if duration is not None:
                    arguments += ['--duration', str(duration)]
                launched.append(worker(project, config, arguments))
                message = f'Worker started; launch log: {launched[-1][1]}'
            elif key == 'k':
                if not selected_profile:
                    raise ValueError('Select a local model profile to qualify')
                launched.append(worker(project, config, ['qualify', selected_profile]))
                message = f'Qualification started; launch log: {launched[-1][1]}'
            elif key in ('b', 's') and directory:
                submit(directory, 'pause' if key == 'b' else 'stop')
                message = 'Control requested; waiting for the run writer.'
            elif key in ('r', 'v') and directory:
                arguments = ['resume' if key == 'r' else 'verify', str(directory)]
                if key == 'r' and duration is not None:
                    arguments += ['--duration', str(duration)]
                launched.append(worker(project, config, arguments))
                message = f'Worker started; launch log: {launched[-1][1]}'
            elif key == 'o':
                if not selected_profile:
                    raise ValueError('Select a local model profile before opening OpenCode')
                if directory and state.get('mode') == 'draft':
                    from .opencode import terminal_launch
                    from .state import lock
                    with lock(directory):
                        terminal_launch(screen, Path(state['work']), profile(config, selected_profile), config)
                elif directory:
                    pending_handoff = directory
                    submit(directory, 'pause')
                    message = 'Preparing paused worktree handoff.'
                else:
                    from .opencode import terminal_launch
                    terminal_launch(screen, project, profile(config, selected_profile), config)
                    message = 'Returned from OpenCode.'
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            message = (exc.stderr or str(exc)) if isinstance(exc, subprocess.CalledProcessError) else str(exc)
            detail, pending_handoff = None, None


def open_dashboard(project, config):
    curses.wrapper(dashboard, project, config)
