import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from contextlib import contextmanager

from sloth.config import load_config
from sloth.opencode import launch, launch_settings, provider_config, terminal_launch
from test_profiles import VALUE


class OpenCodeTest(unittest.TestCase):
    def test_installed_config_precedence_preserves_global_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'config/opencode').mkdir(parents=True)
            original = root / 'config/opencode/opencode.json'
            original.write_text('{"model":"other/unused"}')
            environment = {'HOME': folder, 'XDG_CONFIG_HOME': str(root / 'config'),
                           'XDG_DATA_HOME': str(root / 'data'), 'XDG_CACHE_HOME': str(root / 'cache'),
                           'XDG_STATE_HOME': str(root / 'state'), 'OPENCODE_DISABLE_DEFAULT_PLUGINS': '1',
                           'OPENCODE_CONFIG_DIR': str(root / 'config/opencode'),
                           'OPENCODE_TUI_CONFIG': str(root / 'config/opencode/tui.json'),
                           'OPENCODE_DISABLE_EXTERNAL_SKILLS': '1'}
            config = load_config(root / 'sloth.json')
            before = original.read_bytes()
            with patch.dict(os.environ, environment):
                with launch_settings(root, VALUE, config) as (_, child_env, model):
                    self.assertEqual(model, 'sloth-local/test-model')
                    self.assertNotEqual(child_env['XDG_CONFIG_HOME'], str(root / 'config'))
                    self.assertNotIn('OPENCODE_CONFIG_DIR', child_env)
                    self.assertNotIn('OPENCODE_TUI_CONFIG', child_env)
            self.assertEqual(original.read_bytes(), before)

    def test_no_executable_or_wrong_version_is_actionable(self):
        config = {'tools': {'opencode': '/not/installed/opencode'}}
        with self.assertRaisesRegex(ValueError, 'not installed'):
            launch('.', VALUE, config)
        with patch('sloth.opencode.shutil.which', return_value='/tool'), \
                patch('sloth.opencode.subprocess.run', return_value=subprocess.CompletedProcess([], 0, '2.0.0', '')):
            with self.assertRaisesRegex(ValueError, '1.17.9'):
                launch('.', VALUE, config)

    def test_terminal_is_restored_after_launch_failure(self):
        screen = Mock()
        with patch('curses.def_prog_mode') as save, patch('curses.endwin') as end, \
                patch('curses.reset_prog_mode') as restore, patch('curses.curs_set'), \
                patch('sloth.opencode.launch', side_effect=ValueError('launch failed')):
            with self.assertRaisesRegex(ValueError, 'launch failed'):
                terminal_launch(screen, '.', VALUE, {})
            save.assert_called_once()
            end.assert_called_once()
            restore.assert_called_once()
            screen.refresh.assert_called_once()

    def test_launch_uses_actual_interactive_command_and_terminal_descriptors(self):
        @contextmanager
        def settings(*args):
            yield 'opencode', {}, 'sloth-local/test-model'
        with tempfile.TemporaryDirectory() as folder, patch('sloth.opencode.launch_settings', settings), \
                patch('sloth.opencode.subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as run:
            launch(folder, VALUE, {}, 'Task brief')
            args, kwargs = run.call_args
            self.assertEqual(args[0], ['opencode', folder, '--model', 'sloth-local/test-model', '--prompt', 'Task brief'])
            self.assertNotIn('stdout', kwargs)
            self.assertNotIn('stdin', kwargs)
            self.assertEqual(kwargs['cwd'], Path(folder))
