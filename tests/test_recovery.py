import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sloth.config import load_config
from sloth.runner import checkpoint, reconcile, verify, work_plan
from sloth.state import create, git, load, save
from test_profiles import VALUE
from test_state import repository


class Crash(BaseException):
    pass


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        environment = patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')})
        environment.start()
        self.addCleanup(environment.stop)
        plan = repository(root / 'project')
        self.directory, self.state = create(plan, 'fixture', VALUE, {}, load_config(root / 'config'))
        self.plan = work_plan(self.state)
        self.task = self.plan['tasks'][0]
        self.state.update(task='1.1', attempts={'1.1': 1}, phase='checking', baseline_passed=True)
        (self.plan['project'] / 'answer.txt').write_text('done\n')
        save(self.directory, self.state)

    def test_commit_before_state_write_recovers_once(self):
        from sloth.state import save as real_save
        def interrupted(directory, state):
            if state['phase'] == 'checkpointed':
                raise Crash()
            real_save(directory, state)
        with patch('sloth.runner.save', side_effect=interrupted):
            with self.assertRaises(Crash):
                checkpoint(self.plan, self.task, self.state, 1)
        stale = load(self.directory)
        self.assertIn('pending_commit', stale)
        reconcile(work_plan(stale), stale)
        self.assertEqual(stale['completed'], ['1.1'])
        self.assertEqual(git(stale['work'], 'rev-list', '--count', stale['base'] + '..HEAD'), '1')
        reconcile(work_plan(stale), stale)
        self.assertEqual(stale['completed'], ['1.1'])

    def test_staged_precommit_interruption_rechecks_without_editor(self):
        from sloth.state import git as real_git
        def interrupted(project, *args, **kwargs):
            if 'commit' in args:
                raise Crash()
            return real_git(project, *args, **kwargs)
        with patch('sloth.runner.git', side_effect=interrupted):
            with self.assertRaises(Crash):
                checkpoint(self.plan, self.task, self.state, 1)
        stale = load(self.directory)
        with patch('sloth.runner.editor_args', side_effect=AssertionError('must not invoke editor')):
            reconcile(work_plan(stale), stale)
        self.assertEqual(stale['completed'], ['1.1'])
        self.assertTrue((self.directory / 'recovery.check.log').is_file())

    def test_unknown_history_index_and_checkboxes_are_rejected(self):
        plan = self.plan
        plan['tasks_path'].write_text('- [x] 1.1 Update answer\n')
        with self.assertRaisesRegex(ValueError, 'Checklist'):
            reconcile(plan, self.state)
        git(plan['project'], 'restore', str(plan['tasks_path'].relative_to(plan['project'])))
        (plan['project'] / 'unexpected').write_text('unknown')
        git(plan['project'], 'add', 'unexpected')
        with self.assertRaisesRegex(ValueError, 'staged'):
            reconcile(plan, self.state)
        git(plan['project'], '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
            'commit', '-qm', 'Unknown user commit')
        with self.assertRaisesRegex(ValueError, 'Unexpected HEAD'):
            reconcile(plan, self.state)

    def test_failed_integration_can_recheck_without_model_or_extra_commit(self):
        checkpoint(self.plan, self.task, self.state, 1)
        before = git(self.state['work'], 'rev-parse', 'HEAD')
        with patch('sloth.runner.check', return_value=1):
            with self.assertRaisesRegex(ValueError, 'integration failed'):
                verify(self.directory)
        import json
        self.assertFalse(json.loads((self.directory / 'summary.json').read_text())['ready'])
        with patch('sloth.runner.editor_args', side_effect=AssertionError('no editor expected')):
            final = verify(self.directory)
        self.assertEqual(final['phase'], 'ready')
        self.assertEqual(before, git(self.state['work'], 'rev-parse', 'HEAD'))
        self.assertEqual(final['integration_attempts'], 2)
        self.assertTrue(json.loads((self.directory / 'summary.json').read_text())['ready'])
