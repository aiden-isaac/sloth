from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from helpers import package
from sloth.plan import contract
from sloth.runner import drive, failure_kind
from sloth.state import load, save
from test_profiles import VALUE


class RetryTest(unittest.TestCase):
    def setup_run(self, root):
        plan = contract(package(root / 'work'))
        state = {'version': 1, 'directory': str(root), 'work': str(plan['project']),
                 'project': str(plan['project']), 'phase': 'editing', 'baseline_passed': True,
                 'change': 'example', 'branch': 'sloth/example/fixture', 'base': 'base', 'head': 'head',
                 'task': '1.1', 'initial_done': [], 'completed': [], 'attempts': {'1.1': 1},
                 'config': {}, 'profile': VALUE, 'pinned': {}, 'feedback': '', 'error': None}
        save(root, state)
        return plan

    def run_failure(self, changing=False, endpoint_error=False):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
            root = Path(folder)
            plan = self.setup_run(root)
            for name, value in [('work_plan', plan), ('prepare_aider', {}), ('editor_args', []),
                                ('allowed_diff', None), ('check_pinned', None), ('endpoint_facts', {}),
                                ('reconcile', None)]:
                stack.enter_context(patch('sloth.runner.' + name, return_value=value))
            if endpoint_error:
                stack.enter_context(patch('sloth.runner.endpoint_facts', side_effect=ValueError('offline')))
            def failure(args, log, timeout, control=None):
                number = load(root)['attempts']['1.1']
                if changing:
                    (plan['project'] / 'answer.txt').write_text(str(number))
                Path(log).write_text('same unknown error')
                return {'exit': 1, 'outcome': 'completed', 'seconds': .01}
            invoked = stack.enter_context(patch('sloth.runner.execute', side_effect=failure))
            with self.assertRaises(ValueError):
                drive(root)
            result = load(root)
            self.assertEqual(result['phase'], 'paused')
            return result, invoked.call_count

    def test_exhaustion_survives_restart(self):
        result, calls = self.run_failure(changing=True)
        self.assertEqual(result['attempts']['1.1'], 3)
        self.assertEqual(calls, 2)
        self.assertIn('exhausted', result['error'])

    def test_identical_failure_stops_early(self):
        result, calls = self.run_failure()
        self.assertEqual(calls, 2)
        self.assertIn('Repeated identical', result['error'])

    def test_outage_does_not_charge_an_attempt(self):
        result, calls = self.run_failure(endpoint_error=True)
        self.assertEqual(result['attempts']['1.1'], 1)
        self.assertEqual(calls, 0)

    def test_evidence_classification_is_explicit(self):
        result = {'exit': 1, 'outcome': 'completed'}
        self.assertEqual(failure_kind(result, [], False, 'unknown'), 'unknown_editor_failure')
        self.assertEqual(failure_kind(result, [{'outcome': 'completed', 'finish_reason': 'length'}],
                                      False, ''), 'output_budget')
        self.assertEqual(failure_kind(result, [{'outcome': 'ambiguous_endpoint_failure'}], False, ''),
                         'ambiguous_endpoint_failure')
