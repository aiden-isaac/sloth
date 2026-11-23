import json
from pathlib import Path
import tempfile
import unittest

from sloth.config import load_config


class ConfigTest(unittest.TestCase):
    def test_defaults_and_explicit_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            self.assertEqual(load_config(path)['tools']['aider'], 'aider')
            path.write_text(json.dumps({'tools': {'aider': '/opt/aider/bin/aider'}}))
            self.assertEqual(load_config(path)['tools']['aider'], '/opt/aider/bin/aider')
            path.write_text('{"tools": {"unknown": "something"}}')
            with self.assertRaises(ValueError):
                load_config(path)

    def test_rejects_invalid_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            for value in ([], {'profiles': []}, {'runtime_paths': ['relative']}, {'tools': {'git': 1}}):
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    load_config(path)
