import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.profiles import preflight, profile


VALUE = {'endpoint': 'http://127.0.0.1:8765/v1', 'model': 'test-model', 'context': 16384,
         'output': 2048, 'timeout': 1800, 'edit_format': 'diff'}


class ProfileTest(unittest.TestCase):
    def test_explicit_budgets_and_local_endpoint(self):
        self.assertEqual(profile({'profiles': {'test': VALUE}}, 'test'), VALUE)
        for key, value in [('endpoint', 'http://example.com:80/v1'), ('context', True),
                           ('output', 16384), ('timeout', float('nan')), ('thinking', 'high'),
                           ('edit_format', 'unknown')]:
            changed = dict(VALUE, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                profile({'profiles': {'test': changed}}, 'test')

    def test_model_identity_and_unqualified_profiles(self):
        with tempfile.TemporaryDirectory() as folder:
            config = load_config(Path(folder) / 'absent.json')
            with patch('sloth.profiles.identity', return_value={'profile': VALUE}), \
                    patch('sloth.profiles.request', return_value={'data': [{'id': 'wrong'}]}):
                with self.assertRaisesRegex(ValueError, 'Loaded model differs'):
                    preflight(VALUE, config, folder)
            with patch('sloth.profiles.identity', return_value={'profile': VALUE}), \
                    patch('sloth.profiles.request', side_effect=[{'data': [{'id': 'test-model'}]}, {}]), \
                    patch('sloth.profiles.qualification_path', return_value=Path(folder) / 'missing'):
                with self.assertRaisesRegex(ValueError, 'not qualified'):
                    preflight(VALUE, config, folder)

    def test_missing_tools_and_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            config = load_config(Path(folder) / 'absent.json')
            config['tools']['aider'] = '/missing/aider'
            with self.assertRaisesRegex(ValueError, 'Missing executable: aider'):
                preflight(VALUE, config, folder)
            with patch('sloth.profiles.identity', return_value={'profile': VALUE}):
                config['tools']['bwrap'] = '/usr/bin/false'
                with self.assertRaisesRegex(ValueError, 'Isolation preflight failed'):
                    preflight(VALUE, config, folder)
