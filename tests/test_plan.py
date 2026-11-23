import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sloth.plan import discover, openspec_json


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.change = self.root / 'openspec/changes/example'
        self.change.mkdir(parents=True)
        paths = {}
        for name in ('proposal', 'design', 'specs', 'tasks'):
            p = self.change / (name + '.md')
            p.write_text('content')
            paths[name] = {'existingOutputPaths': [str(p)]}
        self.status = {'schemaName': 'spec-driven',
                       'planningHome': {'kind': 'repo', 'root': str(self.root)},
                       'changeRoot': str(self.change), 'applyRequires': ['tasks'],
                       'artifactPaths': paths,
                       'artifacts': [{'id': n, 'status': 'done', 'requires': deps}
                                     for n, deps in [('proposal', []), ('specs', ['proposal']),
                                                     ('design', ['proposal']), ('tasks', ['specs', 'design'])]]}

    def discover(self, status=None, context=None):
        responses = [context if context is not None else {'root': {'path': str(self.root)}},
                     status or self.status, {'items': [{'valid': True}]}]
        with patch('sloth.plan.openspec_json', side_effect=responses) as call:
            result = discover(self.root, 'example')
            self.assertTrue(all(c.args[1] == 'openspec' for c in call.call_args_list))
            return result

    def test_complete_and_optional_skip(self):
        self.assertEqual(self.discover()['tasks_path'], self.change / 'tasks.md')
        status = copy.deepcopy(self.status)
        status['artifacts'][2]['status'] = 'skipped'
        status['artifactPaths']['design']['existingOutputPaths'] = []
        self.assertNotIn('design', self.discover(status)['artifacts'])

    def test_done_tasks_do_not_hide_missing_dependencies(self):
        status = copy.deepcopy(self.status)
        status['artifacts'][1]['status'] = 'blocked'
        with self.assertRaisesRegex(ValueError, 'Incomplete.*specs'):
            self.discover(status)

    def test_missing_root_and_unsupported_workflows(self):
        with self.assertRaisesRegex(ValueError, 'No OpenSpec root'):
            self.discover(context={'root': None})
        for key, value in [('schemaName', 'other'), ('planningHome', {'kind': 'store'})]:
            status = copy.deepcopy(self.status)
            status[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.discover(status)

    def test_validation_refusal_and_command_errors(self):
        with patch('sloth.plan.openspec_json', side_effect=[{'root': {'path': str(self.root)}},
                   self.status, {'items': [{'valid': False}]}]):
            with self.assertRaisesRegex(ValueError, 'validation failed'):
                discover(self.root, 'example')
        for result in [subprocess.CompletedProcess([], 1, '{"root":null}', ''),
                       subprocess.CompletedProcess([], 0, 'not json', '')]:
            with patch('sloth.plan.subprocess.run', return_value=result) as run:
                with self.assertRaises(ValueError):
                    openspec_json(self.root, 'openspec', 'context')
                self.assertEqual(run.call_args.args[0][0], 'openspec')

    def test_outputs_cannot_escape_change(self):
        self.status['artifactPaths']['tasks']['existingOutputPaths'] = ['/etc/passwd']
        with self.assertRaisesRegex(ValueError, 'outside'):
            self.discover()
