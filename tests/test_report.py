import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.profiles import preflight, qualification_path
from sloth.report import metrics
from sloth.state import atomic_json
from test_profiles import VALUE


class ReportTest(unittest.TestCase):
    def test_missing_metrics_remain_unavailable_and_failures_are_not_success(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = {'directory': folder, 'attempts': {'1.1': 1}, 'completed': []}
            (root / '1.1').mkdir()
            atomic_json(root / '1.1/1.aider.result.json', {'exit': 1, 'seconds': 1.25})
            atomic_json(root / '1.1/1.request.json', [{'outcome': 'completed', 'seconds': .5, 'usage': None}])
            result = metrics(state)
            self.assertEqual(result['verified_tasks'], 0)
            self.assertEqual(result['editor_seconds'], 1.25)
            self.assertIsNone(result['completion_tokens_reported'])
            self.assertIsNone(result['decode_seconds'])
            self.assertEqual(result['responses_with_usage'], 0)

    def test_profile_and_tool_changes_invalidate_a_passing_qualification(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = load_config(root / 'config')
            identity = {'profile': VALUE, 'tools': {'aider': {'version': 'one'}}}
            models = {'data': [{'id': VALUE['model']}]}
            def request(value, route, *args, **kwargs):
                return models if route == '/v1/models' else {}
            with patch('sloth.profiles.identity', return_value=identity), \
                    patch('sloth.profiles.request', side_effect=request), \
                    patch('sloth.profiles.state_home', return_value=root):
                facts = preflight(VALUE, config, root, require_qualification=False)
                path = qualification_path(facts)
                path.parent.mkdir()
                atomic_json(path, {'passed': True, 'identity': facts})
                preflight(VALUE, config, root)
                identity['tools'] = {'aider': {'version': 'two'}}
                with self.assertRaisesRegex(ValueError, 'not qualified'):
                    preflight(VALUE, config, root)
                identity['tools'] = {'aider': {'version': 'one'}}
                identity['profile'] = dict(VALUE, output=1024)
                with self.assertRaisesRegex(ValueError, 'not qualified'):
                    preflight(identity['profile'], config, root)
