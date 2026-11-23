"""Versioned, real OpenCode launches with temporary local-provider settings."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def provider_config(value):
    if 'thinking' in value:
        raise ValueError('OpenCode reasoning override has no verified mapping; select a profile without thinking')
    model = 'sloth-local/' + value['model']
    options = {'baseURL': value['endpoint'], 'apiKey': 'local'}
    return {'model': model, 'small_model': model, 'enabled_providers': ['sloth-local'],
            'provider': {'sloth-local': {'npm': '@ai-sdk/openai-compatible', 'name': 'Sloth Local',
                         'options': options, 'models': {value['model']: {'name': value['model'],
                         'limit': {'context': value['context'], 'output': value['output']}}}}}}


@contextmanager
def launch_settings(project, value, config):
    executable = shutil.which(config['tools']['opencode'])
    if not executable:
        raise ValueError('OpenCode is not installed; configure tools.opencode with its executable path')
    version = subprocess.run([executable, '--version'], text=True, capture_output=True, timeout=10)
    if version.returncode or version.stdout.strip() != '1.17.9':
        raise ValueError('This Sloth integration supports OpenCode 1.17.9; qualify other versions before use')
    with tempfile.TemporaryDirectory(prefix='sloth-opencode-') as folder:
        directory = Path(folder)
        path = directory / 'local.json'
        desired = provider_config(value)
        path.write_text(json.dumps(desired))
        path.chmod(0o600)
        # This release auto-writes global schema metadata; isolate that writable config home.
        environment = dict(os.environ, XDG_CONFIG_HOME=str(directory / 'config'),
                           OPENCODE_CONFIG=str(path), OPENCODE_CONFIG_CONTENT=json.dumps(desired),
                           OPENCODE_DISABLE_PROJECT_CONFIG='1', OPENCODE_DISABLE_MODELS_FETCH='1',
                           OPENCODE_DISABLE_AUTOUPDATE='1')
        environment.pop('OPENCODE_CONFIG_DIR', None)
        environment.pop('OPENCODE_TUI_CONFIG', None)
        result = subprocess.run([executable, 'debug', 'config'], cwd=project, env=environment,
                                text=True, capture_output=True, timeout=30)
        if result.returncode:
            raise ValueError(f'OpenCode rejected local configuration: {result.stderr[-1500:]}')
        actual = json.loads(result.stdout)
        if any(actual.get(key) != desired[key] for key in ('model', 'small_model', 'enabled_providers', 'provider')):
            raise ValueError('OpenCode configuration precedence did not preserve the selected local provider')
        yield executable, environment, desired['model']


def launch(project, value, config, brief=None):
    project = Path(project).resolve()
    with launch_settings(project, value, config) as (executable, environment, model):
        command = [executable, str(project), '--model', model]
        if brief:
            command += ['--prompt', brief]
        result = subprocess.run(command, cwd=project, env=environment)
        if result.returncode:
            raise ValueError(f'OpenCode exited {result.returncode}; inspect its terminal error or local tool compatibility')


def terminal_launch(screen, project, value, config, brief=None):
    import curses
    curses.def_prog_mode()
    curses.endwin()
    try:
        launch(project, value, config, brief)
    finally:
        curses.reset_prog_mode()
        screen.refresh()
        try:
            curses.curs_set(0)
        except curses.error:
            pass
