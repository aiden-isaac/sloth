import os
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.plan import contract
from sloth.state import create, git, load, lock
from helpers import package
from test_profiles import VALUE


def repository(root):
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(['openspec', 'init', '--tools', 'none', '--no-animation', str(root)],
                   check=True, capture_output=True)
    subprocess.run(['openspec', 'new', 'change', 'example'], cwd=root, check=True, capture_output=True)
    plan = contract(package(root))
    git(root, 'init', '-q')
    git(root, 'add', '.')
    git(root, '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'Reviewed package')
    return plan


class StateTest(unittest.TestCase):
    def test_separate_projects_locks_and_original_edits(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            config = load_config(root / 'config')
            directories = []
            for name in ('first', 'second'):
                plan = repository(root / name)
                (plan['project'] / 'answer.txt').write_text('uncommitted user work')
                directory, state = create(plan, 'fixture', VALUE, {}, config, run_id='sameid')
                directories.append(directory)
                self.assertEqual((Path(state['work']) / 'answer.txt').read_text(), 'old\n')
                self.assertEqual((plan['project'] / 'answer.txt').read_text(), 'uncommitted user work')
                self.assertEqual(load(directory)['base'], state['base'])
                self.assertEqual((directory / 'state.json').stat().st_mode & 0o777, 0o600)
                with lock(directory):
                    with self.assertRaisesRegex(ValueError, 'another writer'):
                        with lock(directory):
                            pass
                with self.assertRaises(FileExistsError):
                    create(plan, 'fixture', VALUE, {}, config, run_id='sameid')
            self.assertNotEqual(directories[0], directories[1])

    def test_uncommitted_reviewed_inputs_and_branch_conflicts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            plan = repository(root / 'project')
            config = load_config(root / 'config')
            (plan['project'] / 'check.py').write_text('uncommitted oracle')
            with self.assertRaisesRegex(ValueError, 'must be committed'):
                create(plan, 'fixture', VALUE, {}, config)
            git(plan['project'], 'restore', 'check.py')
            git(plan['project'], 'branch', 'sloth/example/conflict')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                create(plan, 'fixture', VALUE, {}, config, run_id='conflict')
