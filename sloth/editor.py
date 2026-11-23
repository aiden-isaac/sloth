"""Fresh Aider processes with bounded diagnostics and owned-child deadlines."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

from .isolation import sandbox
from .plan import instructions
from .state import atomic_json


def prepare_aider(config, cache):
    executable = shutil.which(config['tools']['aider'])
    if not executable:
        raise ValueError('Aider executable is not installed')
    executable = Path(executable).resolve()
    with executable.open('rb') as stream:
        first = stream.readline(4096).decode().strip()
    if not first.startswith('#!/') or 'python' not in first:
        raise ValueError('Use the Aider 0.86.2 Python entry point in an isolated environment')
    python = Path(first[2:])
    if not python.is_file():
        raise ValueError('Aider entry point has an unavailable Python interpreter')
    venv = python.parent.parent
    raw_base = Path(os.readlink(python)).parent.parent if python.is_symlink() else venv
    if not raw_base.is_absolute():
        raw_base = (python.parent / os.readlink(python)).parent.parent
    cache = Path(cache).resolve()
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    environment = dict(os.environ, TIKTOKEN_CACHE_DIR=str(cache))
    subprocess.run([str(python), '-c',
                    'import tiktoken; tiktoken.get_encoding("cl100k_base"); tiktoken.get_encoding("o200k_base")'],
                   env=environment, check=True, timeout=120, stdout=subprocess.DEVNULL)
    return {'python': python, 'venv': venv, 'base': raw_base.resolve(), 'base_target': raw_base,
            'cache': cache}


def prompt(task, feedback=''):
    message = (f'{task["id"]} {task["title"]}\n{task["acceptance"]}\n'
               'Implement only this task. Edit only the named editable files.\n')
    if feedback:
        message += '\nPrevious attempt did not pass:\n' + feedback.encode()[-2500:].decode(errors='replace')
    return message


def editor_args(plan, task, value, config, runtime, sock, temporary, feedback=''):
    temporary = Path(temporary)
    model = 'openai/' + value['model']
    settings = temporary / 'settings.json'
    settings.write_text(json.dumps([{'name': model, 'extra_params': {'max_tokens': value['output']}}]))
    metadata = temporary / 'metadata.json'
    metadata.write_text(json.dumps({model: {'max_input_tokens': value['context'],
                                          'max_output_tokens': value['output'],
                                          'input_cost_per_token': 0, 'output_cost_per_token': 0}}))
    launcher = temporary / 'aider.py'
    launcher.write_text('import aider.coders.base_coder as base\n'
                        'base.Coder.max_reflections = 0\nbase.RETRY_TIMEOUT = 0\n'
                        'from aider.main import main\nraise SystemExit(main())\n')
    reads = [plan['project'] / name for name in task['read']]
    reads.extend(p for p in instructions(plan['project'], task, plan.get('source_project')) if p not in reads)
    args = sandbox(plan['project'], task['edit'], config['runtime_paths'], config['tools']['bwrap'])
    args += ['--ro-bind', str(runtime['venv']), str(runtime['venv']),
             '--ro-bind', str(runtime['base']), str(runtime['base_target']),
             '--ro-bind', str(runtime['cache']), '/tokenizers',
             '--ro-bind', str(sock), '/model.sock',
             '--ro-bind', str(settings), '/settings.json',
             '--ro-bind', str(metadata), '/metadata.json',
             '--ro-bind', str(launcher), '/sloth-aider.py',
             '--setenv', 'OPENAI_API_BASE', 'http://127.0.0.1:8765/v1',
             '--setenv', 'OPENAI_API_KEY', 'local',
             '--setenv', 'LITELLM_LOCAL_MODEL_COST_MAP', 'True',
             '--setenv', 'TIKTOKEN_CACHE_DIR', '/tokenizers']
    read_names = []
    for index, path in enumerate(reads):
        if path.is_relative_to(plan['project']):
            read_names.append(str(path.relative_to(plan['project'])))
        else:
            target = f'/instructions/{index}.md'
            args += ['--ro-bind', str(path), target]
            read_names.append(target)
    args += ['--', '/bin/sh', '-ec',
             'echo "{}" > /tmp/aider.yml; systemd-socket-activate -l 127.0.0.1:8765 '
             '/usr/lib/systemd/systemd-socket-proxyd /model.sock & exec "$@"',
             'sloth-editor', str(runtime['python']), '/sloth-aider.py',
             '--model', model, '--model-settings-file', '/settings.json',
             '--model-metadata-file', '/metadata.json', '--config', '/tmp/aider.yml',
             '--env-file', '/dev/null', '--no-git', '--no-auto-lint', '--no-auto-test',
             '--no-suggest-shell-commands', '--no-detect-urls', '--no-analytics', '--no-check-update',
             '--no-show-model-warnings', '--no-restore-chat-history',
             '--input-history-file', '/tmp/input', '--chat-history-file', '/tmp/chat',
             '--timeout', str(value['timeout']), '--no-stream', '--no-pretty', '--yes-always',
             '--map-tokens', '0', '--edit-format', value['edit_format'], '--message', prompt(task, feedback)]
    for name in read_names:
        args += ['--read', name]
    return args + task['edit']


def execute(args, log, timeout, control=None):
    start = time.monotonic()
    result = {'exit': None, 'outcome': 'completed', 'seconds': 0}
    process = None
    try:
        with Path(log).open('wb') as stream:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            while process.poll() is None:
                if time.monotonic() - start >= timeout:
                    result['outcome'] = 'deadline'
                    break
                if control and control():
                    result['outcome'] = 'stopped'
                    break
                time.sleep(.1)
    finally:
        if process is not None:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=3)
            result['exit'] = process.returncode
        result['seconds'] = round(time.monotonic() - start, 3)
        atomic_json(Path(log).with_suffix('.result.json'), result)
    return result
