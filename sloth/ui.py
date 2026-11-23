"""Small keyboard dashboard over the same persisted headless runs."""
import curses
import hashlib
from pathlib import Path
import time
import subprocess
import sys
import uuid
import math

from .plan import contract, discover, openspec_json
from .profiles import profile, state_home
from .state import RunBusy, git, load
from .control import submit


HELP = 'a run | o OpenCode | k qualify | r resume | v verify | b pause | s stop | t duration | d diff | l log | n run | c change | m model | p project | q quit'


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
    return [f'Run: {state["directory"]}', f'Branch: {state["branch"]}',
            f'Phase: {state["phase"]} | Task: {task or "-"} | Attempt: {state["attempts"].get(task, 0)}/3',
            f'Verified: {len(state["completed"]) + len(state["initial_done"])}/{state.get("total_tasks", "?")}',
            f'Elapsed: {max(0, int(now - state["started_at"]))}s | Last observed activity: {max(0, int(now - activity))}s ago',
            f'Last check: {check["exit"] if check else "unavailable"}',
            'Token rate / prefill / decode progress: unavailable',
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
        try:
            return [entry['name'] for entry in openspec_json(project, config['tools']['openspec'], 'list').get('changes', [])]
        except (ValueError, OSError):
            return []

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
                    launched.remove((process, log))
            if state:
                lines.extend(status_lines(state))
            else:
                lines.append('Autonomous mode needs a reviewed change; OpenCode can be opened without one.')
            paint(screen, (detail[scroll:] if detail else lines))
            try:
                key = screen.get_wch()
            except curses.error:
                continue
            if key == 'q':
                return
            if key == '\x1b':
                detail, scroll = None, 0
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
            elif key == 'a':
                if not selected_change or not selected_profile:
                    raise ValueError('Autonomous start requires a reviewed OpenSpec change and local model profile')
                contract(discover(project, selected_change, config['tools']['openspec']))
                profile(config, selected_profile)
                arguments = ['run', selected_change, '--profile', selected_profile]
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
                if directory:
                    pending_handoff = directory
                    submit(directory, 'pause')
                    message = 'Preparing paused worktree handoff.'
                else:
                    from .opencode import terminal_launch
                    terminal_launch(screen, project, profile(config, selected_profile), config)
                    message = 'Returned from OpenCode.'
        except (ValueError, OSError) as exc:
            message, detail, pending_handoff = str(exc), None, None


def open_dashboard(project, config):
    curses.wrapper(dashboard, project, config)
