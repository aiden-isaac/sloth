import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.handoff import handoff
from sloth.state import RunBusy, create, load, lock, save
from test_profiles import VALUE
from test_state import repository


class HandoffTest(unittest.TestCase):
    def test_worktree_brief_lock_and_paused_return(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'XDG_STATE_HOME': folder + '/state'}):
            root = Path(folder)
            plan = repository(root / 'project')
            directory, state = create(plan, 'fixture', VALUE, {}, load_config(root / 'config'))
            state.update(task='1.1', phase='paused', attempts={'1.1': 3}, feedback='Independent check rejected the edit')
            save(directory, state)
            (Path(state['work']) / 'answer.txt').write_text('partial\n')
            seen = []
            def launch(work, text):
                with self.assertRaises(RunBusy):
                    with lock(directory):
                        pass
                seen.append((work, text))
                (work / 'answer.txt').write_text('manual repair\n')
            handoff(directory, launch)
            self.assertEqual(seen[0][0], Path(state['work']))
            self.assertIn('Attempts already used: 3/3', seen[0][1])
            self.assertIn('partial', seen[0][1])
            self.assertEqual(load(directory)['phase'], 'paused')
            self.assertEqual((plan['project'] / 'answer.txt').read_text(), 'old\n')
            with lock(directory), self.assertRaises(RunBusy):
                handoff(directory, lambda *args: self.fail('must not overlap active writer'))
            self.assertIn('pause', (directory / 'control.json').read_text())
