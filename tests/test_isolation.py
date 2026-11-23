from pathlib import Path
import subprocess
import tempfile
import unittest
import os

from sloth.isolation import sandbox


class IsolationTest(unittest.TestCase):
    def test_real_editor_persistence_and_network_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'editable').write_text('before')
            (root / 'oracle').write_text('trusted')
            (root / '.git').mkdir()
            (root / '.git/config').write_text('secret git controls')
            (root / 'new').mkdir()
            (root / 'new/file').touch()
            subprocess.run(sandbox(root, ['editable', 'new/file']) + ['--', 'sh', '-ec',
                'echo after > editable; echo new > new/file; echo tampered > oracle; '
                'touch scratch; test ! -e .git/config; test ! -e /home/aiden/.ssh; '
                'test "$(wc -l < /proc/net/route)" -eq 1'], check=True)
            self.assertEqual((root / 'editable').read_text(), 'after\n')
            self.assertEqual((root / 'new/file').read_text(), 'new\n')
            self.assertEqual((root / 'oracle').read_text(), 'trusted')
            self.assertFalse((root / 'scratch').exists())

    def test_real_verifier_writes_stay_in_scratch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'source').write_text('original')
            subprocess.run(sandbox(root) + ['--', 'sh', '-ec', 'echo changed > source; touch build'], check=True)
            self.assertEqual((root / 'source').read_text(), 'original')
            self.assertFalse((root / 'build').exists())

    def test_refuses_unsafe_bindings(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('/', str(Path.home()), '/tmp', '/missing-dependency', '/usr/../' + str(Path.home()).lstrip('/')):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    sandbox(Path(folder), runtime_paths=[name])
            root = Path(folder)
            (root / 'file').write_text('original')
            os.link(root / 'file', root / 'linked')
            with self.assertRaisesRegex(ValueError, 'hard-linked'):
                sandbox(root, ['file'])
