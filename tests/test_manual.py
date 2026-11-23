import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.runner import verify
from sloth.state import create, git, load, save
from test_profiles import VALUE
from test_state import repository


class ManualTest(unittest.TestCase):
    def test_failed_then_successful_manual_repair_at_exhausted_budget(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            plan = repository(root / 'project')
            (plan['project'] / 'check.py').write_text(
                'from pathlib import Path\nraise SystemExit(0 if Path("answer.txt").read_text().strip()=="done" else 1)\n')
            git(plan['project'], 'add', 'check.py')
            git(plan['project'], '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'Independent oracle')
            directory, state = create(plan, 'fixture', VALUE, {}, load_config(root / 'config'))
            state.update(task='1.1', phase='paused', resume_phase='repair', attempts={'1.1': 3},
                         manual_pending=True, baseline_passed=True)
            save(directory, state)
            work = Path(state['work'])
            (work / 'answer.txt').write_text('still wrong\n')
            with patch('sloth.runner.editor_args', side_effect=AssertionError('manual verification cannot invoke editor')):
                with self.assertRaisesRegex(ValueError, 'Manual repair did not pass'):
                    verify(directory)
                self.assertEqual(load(directory)['completed'], [])
                (work / 'answer.txt').write_text('done\n')
                result = verify(directory)
            self.assertEqual(result['phase'], 'ready')
            self.assertEqual(result['attempts']['1.1'], 3)
            self.assertIn('Sloth-Author: manual', git(work, 'log', '-1', '--format=%B'))
            self.assertEqual((plan['project'] / 'answer.txt').read_text(), 'old\n')
            (work / 'check.py').write_text('raise SystemExit(0)\n')
            with self.assertRaisesRegex(ValueError, 'Reviewed inputs changed'):
                verify(directory)
