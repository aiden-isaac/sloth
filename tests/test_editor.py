from pathlib import Path
import tempfile
import threading
import unittest

from sloth.config import load_config
from sloth.editor import editor_args, execute, prepare_aider, prompt
from sloth.plan import contract
from sloth.profiles import state_home
from sloth.relay import Relay
from helpers import package
from model import server
from test_profiles import VALUE


class EditorTest(unittest.TestCase):
    def test_real_aider_fresh_context_and_partial_repairs(self):
        with tempfile.TemporaryDirectory() as folder, server([
                ('answer.txt', 'old', 'first'), ('answer.txt', 'first', 'done'),
                ('other.txt', 'old', 'done')]) as api:
            root = Path(folder)
            plan = contract(package(root / 'project'))
            config = load_config(root / 'absent-config')
            runtime = prepare_aider(config, state_home() / 'tokenizers')
            value = dict(VALUE, endpoint=f'http://127.0.0.1:{api.server_port}/v1', timeout=30)
            thread = threading.Thread(target=api.serve_forever, daemon=True)
            thread.start()
            try:
                task = dict(plan['tasks'][0], title='Unique first task')
                for index in range(3):
                    if index == 2:
                        (plan['project'] / 'other.txt').write_text('old\n')
                        task = dict(task, id='1.2', title='Separate second task', edit=['other.txt'])
                    temporary = root / str(index)
                    temporary.mkdir()
                    with Relay(temporary / 'model.sock', value):
                        args = editor_args(plan, task, value, config, runtime, temporary / 'model.sock',
                                           temporary, 'Fix the rejected output' if index == 1 else '')
                        result = execute(args, temporary / 'aider.log', 40)
                    self.assertEqual(result['exit'], 0, (temporary / 'aider.log').read_text()[-4000:])
                self.assertEqual((plan['project'] / 'answer.txt').read_text(), 'done\n')
                self.assertEqual((plan['project'] / 'other.txt').read_text(), 'done\n')
                third = str(api.messages[2])
                self.assertNotIn('Unique first task', third)
                self.assertNotIn('Fix the rejected output', third)
                self.assertEqual(len(api.messages), 3)
            finally:
                api.shutdown()
                thread.join()

    def test_bounded_feedback_and_deadline(self):
        task = {'id': '1.1', 'title': 'Task', 'acceptance': 'Behavior'}
        self.assertLess(len(prompt(task, 'x' * 100000)), 2800)
        with tempfile.TemporaryDirectory() as folder:
            result = execute(['sleep', '10'], Path(folder) / 'log', .1)
            self.assertEqual(result['outcome'], 'deadline')
            self.assertLess(result['seconds'], 4)
