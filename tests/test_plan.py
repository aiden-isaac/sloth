import copy
import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sloth.plan import baseline, check_pinned, contract, discover, fingerprint, instructions, openspec_json
from helpers import package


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


class ContractTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.plan = package(self.temp.name)
        self.path = self.plan['change_root'] / 'runner.json'
        self.data = json.loads(self.path.read_text())

    def load(self):
        self.path.write_text(json.dumps(self.data))
        return contract(self.plan)

    def test_existing_and_new_regular_files(self):
        self.data['tasks']['1.1']['edit'].append('new/fresh.py')
        self.assertEqual(self.load()['tasks'][0]['id'], '1.1')
        self.assertFalse((self.plan['project'] / 'new').exists())

    def test_invalid_contracts(self):
        original = copy.deepcopy(self.data)
        for field, value in [('version', True), ('planning_review', {}), ('tasks', {}),
                             ('verify_files', []), ('baseline_check', 'python3 check.py')]:
            self.data = copy.deepcopy(original)
            self.data[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.load()

    def test_unsafe_and_protected_paths(self):
        root = self.plan['project']
        (root / 'linked').symlink_to(root)
        for name in ('check.py', '../escape', '/etc/passwd', '.git/config',
                     'src/.git/config', 'openspec/changes/example/design.md', 'linked/answer.txt', '.'):
            self.data['tasks']['1.1']['edit'] = [name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.load()

    def test_normalized_read_edit_overlap_is_rejected(self):
        self.data['tasks']['1.1']['read'] = ['./answer.txt']
        with self.assertRaisesRegex(ValueError, 'read-only'):
            self.load()

    def test_hard_linked_edits_cannot_modify_another_path(self):
        root = self.plan['project']
        os.link(root / 'answer.txt', root / 'another-path')
        with self.assertRaisesRegex(ValueError, 'hard-linked'):
            self.load()

    def test_duplicate_unmapped_and_structural_tasks(self):
        self.plan['tasks_path'].write_text('- [ ] 1.1 First\n- [ ] 1.1 Duplicate\n')
        with self.assertRaisesRegex(ValueError, 'unique'):
            self.load()
        self.plan['tasks_path'].write_text('- [ ] 1.2 Missing mapping\n')
        with self.assertRaisesRegex(ValueError, 'match'):
            self.load()
        self.plan['tasks_path'].write_text('- [ ] 1.1 First\n')
        self.data['tasks']['1.1']['delete'] = ['answer.txt']
        with self.assertRaisesRegex(ValueError, 'structural'):
            self.load()

    def test_duplicate_json_keys_and_missing_read_input(self):
        self.path.write_text('{"version":1,"version":2}')
        with self.assertRaisesRegex(ValueError, 'Duplicate JSON'):
            contract(self.plan)
        self.data['tasks']['1.1']['read'] = ['missing.txt']
        with self.assertRaisesRegex(ValueError, 'Missing required'):
            self.load()

    def test_pinning_and_instructions(self):
        root = self.plan['project']
        (root / 'AGENTS.md').write_text('Root instructions')
        (root / 'src').mkdir()
        (root / 'src/AGENTS.md').write_text('Scoped instructions')
        self.data['tasks']['1.1']['edit'] = ['src/new.py']
        plan = self.load()
        self.assertEqual(instructions(root, plan['tasks'][0])[-2:], [root / 'AGENTS.md', root / 'src/AGENTS.md'])
        pinned = fingerprint(plan)
        self.plan['tasks_path'].write_text('- [x] 1.1 Update answer\n')
        check_pinned(plan, pinned)
        (root / 'check.py').write_text('changed oracle')
        with self.assertRaisesRegex(ValueError, 'check.py'):
            check_pinned(plan, pinned)

    def test_task_title_drift(self):
        plan = self.load()
        pinned = fingerprint(plan)
        plan['tasks_path'].write_text('- [ ] 1.1 Different task\n')
        with self.assertRaisesRegex(ValueError, 'tasks.md'):
            check_pinned(plan, pinned)

    def test_baseline_is_not_task_acceptance(self):
        plan = self.load()
        root = plan['project']
        (root / 'check.py').write_text('raise SystemExit(0)\n')
        plan['tasks'][0]['check'] = ['python3', '-c', 'raise SystemExit(1)']
        seen = []
        def execute(args):
            seen.append(args)
            return subprocess.run(args, cwd=root, check=False).returncode
        baseline(plan, execute)
        self.assertEqual(seen, [plan['contract']['baseline_check']])
        (root / 'check.py').write_text('raise SystemExit(1)\n')
        with self.assertRaisesRegex(ValueError, 'no editor attempt'):
            baseline(plan, execute)
