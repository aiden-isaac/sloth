import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.profiles import preflight, qualification_path, state_home
from sloth.qualification import qualify
from model import server
from test_profiles import VALUE


class QualificationTest(unittest.TestCase):
    def test_real_aider_qualification_and_completed_resume(self):
        source = state_home() / 'tokenizers'
        with tempfile.TemporaryDirectory() as folder, server() as api, \
                patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            shutil.copytree(source, state_home() / 'tokenizers', dirs_exist_ok=True)
            config_file = root / 'config.json'
            value = dict(VALUE, endpoint=f'http://127.0.0.1:{api.server_port}/v1', timeout=30)
            config_file.write_text(json.dumps({'profiles': {'fixture': value}}))
            config = load_config(config_file)
            thread = threading.Thread(target=api.serve_forever, daemon=True)
            thread.start()
            try:
                result = qualify('fixture', config)
                self.assertTrue(result['passed'])
                self.assertTrue(result['completed_task_resume'])
                self.assertEqual(len(api.messages), 2)
                self.assertEqual(result['attempts'], {'1.1': 2})
                facts = preflight(value, config, root / 'storage')
                self.assertTrue(json.loads(qualification_path(facts).read_text())['passed'])
            finally:
                api.shutdown()
                thread.join()
