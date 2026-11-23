import fcntl
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest


class TerminalTest(unittest.TestCase):
    def test_keyboard_readiness_and_small_terminal(self):
        with tempfile.TemporaryDirectory() as folder:
            master, slave = pty.openpty()
            fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 24, 120, 0, 0))
            process = subprocess.Popen([sys.executable, '-m', 'sloth', '--project', folder,
                                        '--config', folder + '/config.json'],
                                       stdin=slave, stdout=slave, stderr=slave,
                                       env=dict(os.environ, TERM='xterm-256color', NO_COLOR='1'))
            os.close(slave)
            output = bytearray()
            try:
                deadline = time.monotonic() + 15
                sent = resized = False
                while time.monotonic() < deadline and process.poll() is None:
                    if select.select([master], [], [], .1)[0]:
                        output.extend(os.read(master, 65536))
                    if b'Sloth' in output and not sent:
                        os.write(master, b'a')
                        sent = True
                    if b'Autonomous start requires' in output and not resized:
                        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 6, 30, 0, 0))
                        os.kill(process.pid, signal.SIGWINCH)
                        resized = True
                    if resized and b'compact view' in output:
                        os.write(master, b'q')
                self.assertEqual(process.wait(timeout=3), 0, output[-2000:].decode(errors='replace'))
                self.assertIn(b'No changes', output)
                self.assertIn(b'compact view', output)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                os.close(master)
