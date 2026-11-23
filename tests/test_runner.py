import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.runner import drive
from sloth.state import create, git, load
from model import server
from test_profiles import VALUE
from test_state import repository


class RunnerTest(unittest.TestCase):
    def test_real_aider_independent_rejection_then_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder, server() as api:
            root = Path(folder)
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')}):
                plan = repository(root / 'project')
                (plan['project'] / 'check.py').write_text(
                    'from pathlib import Path\nimport sys\n'
                    'if len(sys.argv)>1 and sys.argv[1]=="baseline": raise SystemExit(0)\n'
                    'value=Path("answer.txt").read_text().strip()\n'
                    'print("Expected done, got",value)\nraise SystemExit(0 if value=="done" else 1)\n')
                import json
                contract = plan['contract']
                contract['baseline_check'].append('baseline')
                plan['contract_path'].write_text(json.dumps(contract))
                git(plan['project'], 'add', '.')
                git(plan['project'], '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                    'commit', '-qm', 'Independent behavioral checks')
                config = load_config(root / 'missing')
                value = dict(VALUE, endpoint=f'http://127.0.0.1:{api.server_port}/v1', timeout=30)
                directory, state = create(plan, 'fixture', value, {}, config)
                hook = plan['project'] / '.git/hooks/pre-commit'
                hook.write_text('#!/bin/sh\nexit 1\n')
                hook.chmod(0o755)
                thread = threading.Thread(target=api.serve_forever, daemon=True)
                thread.start()
                # Tokenizer data is a prepared dependency, shared read-only by the editor.
                import shutil
                from sloth.profiles import state_home
                source = Path.home() / '.local/state/sloth/tokenizers'
                shutil.copytree(source, state_home() / 'tokenizers', dirs_exist_ok=True)
                try:
                    result = drive(directory)
                    self.assertEqual(result['phase'], 'ready')
                    self.assertEqual(result['attempts'], {'1.1': 2})
                    self.assertEqual((plan['project'] / 'answer.txt').read_text(), 'old\n')
                    self.assertEqual(git(state['work'], 'show', 'HEAD:answer.txt'), 'done')
                    self.assertIn('- [x] 1.1', git(state['work'], 'show', 'HEAD:openspec/changes/example/tasks.md'))
                    self.assertIn('Sloth-Run:', git(state['work'], 'log', '-1', '--format=%B'))
                    changed = set(git(state['work'], 'diff-tree', '--no-commit-id', '--name-only', '-r', 'HEAD').splitlines())
                    self.assertEqual(changed, {'answer.txt', 'openspec/changes/example/tasks.md'})
                    self.assertEqual(len(api.messages), 2)
                    self.assertEqual(load(directory)['completed'], ['1.1'])
                finally:
                    api.shutdown()
                    thread.join()
