"""Quiescent manual editing of the current autonomous worktree."""
from pathlib import Path

from .control import submit
from .runner import work_plan
from .state import RunBusy, git, load, lock, save


def brief(plan, state):
    completed = set(state['initial_done'] + state['completed'])
    task = next((t for t in plan['tasks'] if t['id'] == state.get('task') and t['id'] not in completed), None)
    if task is None:
        task = next((t for t in plan['tasks'] if t['id'] not in completed), None)
    parts = [f'Sloth run: {state["directory"]}', f'Worktree: {state["work"]}',
             f'Branch: {state["branch"]}', f'Current failure: {state.get("error") or "manual inspection"}',
             'Autonomous execution is paused. Preserve planning and independent verification inputs.']
    if task:
        parts += [f'Task {task["id"]}: {task["title"]}', task['acceptance'],
                  f'Editable files: {task["edit"]}', f'Read-only requirements/context: {task["read"]}',
                  f'Attempts already used: {state["attempts"].get(task["id"], 0)}/3',
                  f'Independent check: {task["check"]}']
        for name in task['read']:
            parts.append(f'Context excerpt {name}:\n' + (plan['project'] / name).read_text()[:2500])
        state['task'] = task['id']
    else:
        parts.append('All tasks have checkpoints. Inspect the final integration result; do not invent new task completion.')
    parts.append('Latest failure feedback:\n' + state.get('feedback', '')[-2500:])
    parts.append('Partial diff excerpt:\n' + git(plan['project'], 'diff', '--no-ext-diff', '--no-textconv', 'HEAD',
                                               tool=state['config']['tools']['git'], strip=False)[-5000:])
    untracked = git(plan['project'], 'ls-files', '--others', '--exclude-standard', '-z',
                    tool=state['config']['tools']['git'], strip=False).split('\0')
    for name in filter(None, untracked):
        if task and name in task['edit']:
            parts.append(f'New file excerpt {name}:\n' + (plan['project'] / name).read_text()[:2000])
    text = '\n\n'.join(parts)
    if len(text) > 14000:
        text = text[:14000] + '\n[Brief truncated; inspect the full worktree, task contract, and retained logs.]'
    return text


def handoff(directory, launch):
    try:
        with lock(directory):
            state = load(directory)
            plan = work_plan(state)
            text = brief(plan, state)
            (Path(directory) / 'handoff.md').write_text(text)
            if state['phase'] != 'paused':
                state['resume_phase'] = state['phase']
            state.update(phase='paused', manual_pending=True, error='Manual OpenCode session; verify changes before resuming')
            save(directory, state)
            try:
                launch(Path(state['work']), text)
            finally:
                state.update(phase='paused', error='Returned from OpenCode; request verification before resuming')
                save(directory, state)
    except RunBusy:
        submit(directory, 'pause')
        raise
