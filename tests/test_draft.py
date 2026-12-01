import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sloth import draft
from sloth.config import load_config
from sloth.runner import drive, verify
from sloth.state import create, git
from sloth.ui import new_project, dashboard
from test_profiles import VALUE


class DraftTest(unittest.TestCase):
    def test_wizard_to_unchecked_output_and_resume(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder}):
            root = Path(folder) / 'new project'
            config = load_config(Path(folder) / 'config')
            screen = Mock()
            screen.get_wch.return_value = '\n'
            with patch('sloth.ui.input_text', side_effect=[
                    str(root), 'Build a playground', 'Make canvas', 'index.html',
                    'Add controls', 'index.html', '']), patch('sloth.ui.paint'):
                self.assertEqual(new_project(screen, root.parent, config), root)
            plan = draft.plan(root)
            self.assertEqual(git(root, 'status', '--porcelain'), '')
            config['profiles']['test'] = VALUE
            screen.get_wch.side_effect = ['D', 'q']
            with patch('sloth.ui.paint'), patch('sloth.ui.worker') as worker:
                worker.return_value = (Mock(poll=lambda: None), Path(folder)/'log')
                dashboard(screen, root, config)
                self.assertEqual(worker.call_args.args[2], ['run','draft','--profile','test','--draft','--brief'])
            directory, state = create(plan, 'test', VALUE, {}, config, mode='draft', manifest=True)
            output = Path(state['work']) / 'index.html'
            def edit(args, log, timeout, control):
                if output.read_text():
                    output.write_text('second task saw the partial draft')
                    return dict(exit=0, outcome='completed', seconds=1)
                output.write_text('partial draft')
                return dict(exit=1, outcome='completed', seconds=1)
            with (patch('sloth.runner.endpoint_facts'), patch('sloth.runner.prepare_aider'),
                  patch('sloth.runner.editor_args'), patch('sloth.runner.execute', side_effect=edit) as editor,
                  patch('sloth.runner.check', side_effect=AssertionError('unexpected verification'))):
                result = drive(directory)
                self.assertEqual(result['phase'], 'draft_finished')
                self.assertEqual(result['completed'], [])
                self.assertEqual(result['draft_results']['1.1']['exit'], 1)
                self.assertEqual(output.read_text(), 'second task saw the partial draft')
                drive(directory)
                self.assertEqual(editor.call_count, 2)
            with self.assertRaisesRegex(ValueError, 'Unchecked'):
                verify(directory)
            self.assertFalse((root/'index.html').exists())

    def test_cancel_and_invalid_paths_leave_folder_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'new'
            with patch('sloth.ui.input_text', side_effect=[str(root), None]):
                self.assertIsNone(new_project(Mock(), root.parent, {}))
            for name in ['../outside', 'src/.git/config', 'AGENTS.md', draft.MANIFEST]:
                with self.assertRaises(ValueError):
                    draft.prepare(root, 'test', [dict(title='task', edit=[name])], 'git')
            self.assertFalse(root.exists())

    def test_profile_dialog_uses_served_context_and_preserves_other_settings(self):
        from sloth.state import atomic_json
        from sloth.ui import connect_profile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'sloth.json'
            atomic_json(path, {'profiles': {'old': VALUE}, 'runtime_paths': ['/etc/fonts']})
            with (patch('sloth.ui.input_text', side_effect=[
                    'new', 'http://127.0.0.1:8877/v1', '32768', '6144', '5400']),
                  patch('sloth.ui.request', return_value={'data': [{'id': 'loaded-model'}]}),
                  patch('sloth.ui.endpoint_facts', return_value={'served_context': 32768})):
                connect_profile(Mock(), load_config(path), 'old')
            config = load_config(path)
            self.assertEqual(config['profiles']['old'], VALUE)
            self.assertEqual(config['profiles']['new']['model'], 'loaded-model')
            self.assertEqual(config['profiles']['new']['output'], 6144)
            self.assertEqual(config['runtime_paths'], ['/etc/fonts'])
            with (patch('sloth.ui.input_text', side_effect=['bad', 'https://example.com/v1']),
                  patch('sloth.ui.request') as request, self.assertRaises(ValueError)):
                connect_profile(Mock(), config, None)
            request.assert_not_called()

    def test_particle_engine_launch_uses_settings_selected_in_tui(self):
        from sloth.ui import load_model
        with tempfile.TemporaryDirectory() as folder:
            weights = Path(folder)/'model with spaces.gguf'
            weights.touch()
            with (patch('sloth.ui.input_text', side_effect=[
                    '/bin/true', str(weights), '8877', '32768', 'particle']),
                  patch('sloth.ui.subprocess.run') as run):
                load_model(Mock())
            argv = run.call_args.args[0]
            self.assertIn('MemoryMax=7G', argv)
            self.assertIn('CUDA0', argv)
            self.assertEqual(argv[-4:], ['-c', '32768', '-m', str(weights)])
