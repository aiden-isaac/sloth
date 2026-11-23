import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest.mock import patch

from helpers import package
from model import server
from sloth.config import load_config
from sloth.handoff import handoff
from sloth.profiles import state_home
from sloth.qualification import qualify
from sloth.state import git, load
from sloth.ui import runs
from test_profiles import VALUE
from test_state import repository


class IntegrationTest(unittest.TestCase):
    def test_cli_tui_pause_resume_manual_repair_and_integration(self):
        tokenizer_source = state_home() / 'tokenizers'
        with tempfile.TemporaryDirectory() as folder, server() as api, \
                patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            shutil.copytree(tokenizer_source, state_home() / 'tokenizers', dirs_exist_ok=True)
            value = dict(VALUE, endpoint=f'http://127.0.0.1:{api.server_port}/v1', timeout=30)
            config_file = root / 'config.json'
            config_file.write_text(json.dumps({'profiles': {'fixture': value}}))
            config = load_config(config_file)
            thread = threading.Thread(target=api.serve_forever, daemon=True)
            thread.start()
            processes = []
            master = None
            try:
                qualify('fixture', config)
                plan = repository(root / 'project')
                project = plan['project']
                (project / 'second.txt').write_text('old\n')
                plan['tasks_path'].write_text('- [ ] 1.1 Update answer\n- [ ] 1.2 Update second answer\n')
                data = plan['contract']
                data['baseline_check'] = ['python3', 'check.py', 'baseline']
                data['final_check'] = ['python3', 'check.py', 'integration']
                data['tasks']['1.1']['check'] = ['python3', 'check.py', 'one']
                data['tasks']['1.2'] = {'edit': ['second.txt'], 'read': [],
                    'acceptance': 'Change old to done in second.txt.', 'check': ['python3', 'check.py', 'two']}
                plan['contract_path'].write_text(json.dumps(data))
                (project / 'check.py').write_text(
                    'from pathlib import Path\nimport sys\nmode=sys.argv[1]\n'
                    'if mode=="baseline": raise SystemExit(0)\n'
                    'names={"one":["answer.txt"],"two":["second.txt"],"integration":["answer.txt","second.txt"]}[mode]\n'
                    'ok=all(Path(n).read_text().strip()=="done" for n in names)\n'
                    'print("Independent acceptance:", "pass" if ok else "expected done")\n'
                    'raise SystemExit(0 if ok else 1)\n')
                git(project, 'add', '.')
                git(project, '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'Two reviewed tasks')
                command = [sys.executable, '-m', 'sloth', '--project', str(project), '--config', str(config_file)]
                before = len(api.messages)
                missing = plan['tasks_path'].read_text()
                plan['tasks_path'].unlink()
                rejected = subprocess.run([*command, 'run', 'example', '--profile', 'fixture'],
                                          capture_output=True, text=True, timeout=30)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertEqual(len(api.messages), before)
                plan['tasks_path'].write_text(missing)
                api.messages.clear()
                api.patches = [('answer.txt', 'old', 'done'), ('second.txt', 'old', 'wrong'),
                               ('second.txt', 'wrong', 'wrong')]
                api.gate, api.started = threading.Event(), threading.Event()
                process = subprocess.Popen([*command, 'run', 'example', '--profile', 'fixture'],
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                processes.append(process)
                self.assertTrue(api.started.wait(timeout=35), 'worker did not reach its first generation')
                directory = runs(project)[0]
                master, slave = pty.openpty()
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 120, 0, 0))
                observer = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave,
                                            env=dict(os.environ, TERM='xterm-256color'))
                processes.append(observer)
                os.close(slave)
                output = bytearray()
                deadline = time.monotonic() + 15
                requested = False
                while time.monotonic() < deadline:
                    if select.select([master], [], [], .1)[0]:
                        output.extend(os.read(master, 65536))
                    if b'Sloth' in output and not requested:
                        os.write(master, b'b')
                        requested = True
                    if (directory / 'control.json').exists():
                        break
                self.assertTrue((directory / 'control.json').exists(), output[-1500:])
                os.write(master, b'q')
                self.assertEqual(observer.wait(timeout=5), 0)
                self.assertIsNone(process.poll(), 'closing the observer must not kill the active runner')
                api.gate.set()
                stdout, _ = process.communicate(timeout=35)
                self.assertEqual(process.returncode, 0, stdout)
                paused = load(directory)
                self.assertEqual(paused['phase'], 'paused')
                self.assertEqual(paused['completed'], ['1.1'])
                self.assertEqual(len(api.messages), 1)
                resumed = subprocess.run([*command, 'resume', str(directory)],
                                         capture_output=True, text=True, timeout=45)
                self.assertNotEqual(resumed.returncode, 0)
                self.assertEqual(load(directory)['completed'], ['1.1'])
                self.assertEqual(len(api.messages), 3)
                handoff(directory, lambda work, text: (work / 'second.txt').write_text('done\n'))
                verified = subprocess.run([*command, 'verify', str(directory)],
                                          capture_output=True, text=True, timeout=30)
                self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
                final = load(directory)
                self.assertEqual(final['phase'], 'ready')
                self.assertEqual(final['completed'], ['1.1', '1.2'])
                self.assertEqual(final['attempts'], {'1.1': 1, '1.2': 2})
                self.assertEqual(git(final['work'], 'rev-list', '--count', final['base'] + '..HEAD'), '2')
                self.assertEqual((project / 'answer.txt').read_text(), 'old\n')
                self.assertEqual((project / 'second.txt').read_text(), 'old\n')
                self.assertEqual(len(api.messages), 3)
                self.assertTrue((directory / 'summary.json').is_file())
            finally:
                if hasattr(api, 'gate'):
                    api.gate.set()
                for process in processes:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)
                    if process.stdout is not None:
                        process.stdout.close()
                if master is not None:
                    os.close(master)
                api.shutdown()
                thread.join()
