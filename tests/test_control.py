import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from sloth.control import poll, submit
from sloth.editor import execute
from sloth.runner import boundary_pause
from sloth.state import save
from sloth.ui import worker


class ControlTest(unittest.TestCase):
    def test_stop_terminates_owned_process_group(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = {'directory': str(root), 'phase': 'editing'}
            timer = threading.Timer(.2, submit, args=(root, 'stop'))
            timer.start()
            try:
                result = execute(['sh', '-c', f'sleep 30 & echo $! > {root}/child; wait'],
                                 root / 'log', 30, control=lambda: poll(state))
            finally:
                timer.join()
            self.assertEqual(result['outcome'], 'stopped')
            self.assertLess(result['seconds'], 4)
            child = int((root / 'child').read_text())
            proc = Path(f'/proc/{child}/stat')
            if proc.exists():
                self.assertEqual(proc.read_text().split()[2], 'Z')

    def test_pause_and_duration_are_task_boundary_controls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            state = {'directory': str(root), 'phase': 'checkpointed', 'project': 'project', 'change': 'change',
                     'branch': 'review', 'base': 'base', 'head': 'head', 'work': 'work',
                     'completed': ['1.1'], 'initial_done': [], 'attempts': {}, 'error': None}
            submit(root, 'pause')
            self.assertFalse(poll(state))
            self.assertTrue(boundary_pause(state))
            self.assertEqual(state['completed'], ['1.1'])
            state.update(pause_requested=False, deadline=time.time() - 1, phase='checkpointed')
            self.assertTrue(boundary_pause(state))
            self.assertIn('duration', state['error'])

    def test_worker_is_detached_from_observer_stdio_and_session(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder}):
            executable = Path(folder) / 'python'
            executable.write_text('#!/bin/sh\nsleep 30\n')
            executable.chmod(0o755)
            with patch('sloth.ui.sys.executable', str(executable)):
                process, log = worker(folder, {'config_file': folder + '/config'}, ['run', 'example'])
            try:
                self.assertEqual(os.getsid(process.pid), process.pid)
                self.assertIsNone(process.poll())
                self.assertTrue(log.is_file())
            finally:
                import signal
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=3)
