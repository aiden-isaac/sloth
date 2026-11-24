import tempfile
import unittest
from unittest.mock import patch

from sloth import fleet


class FleetTests(unittest.TestCase):
    def test_parallel_takeover_and_dependent_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            f.online.update(dict.fromkeys(fleet.LANES, True))
            planner = f.claim('subscription')
            tasks = [dict(title='Make ' + s, floor=level, deps=deps, read=[], edit=[s],
                          check=['true']) for s, level, deps in
                     [('a', 1, []), ('b', 2, []), ('c', 3, []), ('d', 3, ['1.1'])]]
            real = fleet.run
            def command(args, cwd, **kw):
                if args[0] not in ('openspec', 'podman'):
                    return real(args, cwd, **kw)
            with patch.object(fleet, 'run', command), patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
                f.finish('subscription', planner, dict(tasks=tasks, spec='spec', proposal='p', design='d'))
                del f.active['subscription']
                with self.assertRaisesRegex(ValueError, 'capability floor'):
                    f.assign('demo', '1.3', 'laptop')
                f.assign('demo', '1.2', 'jarlaxle')
                self.assertEqual(fleet.Fleet(tmp).assignments(repo)['1.2'], 'jarlaxle')
                a, b, c = [f.claim(lane) for lane in fleet.LANES]
                f.control('jarlaxle', 'drain')
                self.assertEqual(f.active['jarlaxle'], b)
                f.control('jarlaxle', 'enabled')
                f.control('laptop', 'offline')
                f.finish('jarlaxle', b, {'files': {'b': 'ok'}})
                del f.active['jarlaxle']
                replacement = f.claim('jarlaxle')
                self.assertEqual(replacement['id'], a['id'])
                with self.assertRaisesRegex(ValueError, 'superseded'):
                    f.finish('laptop', a, {'files': {'a': 'stale'}})
                f.finish('jarlaxle', replacement, {'files': {'a': 'fresh'}})
                del f.active['jarlaxle']
                self.assertIsNone(f.claim('jarlaxle'))
                f.finish('subscription', c, {'files': {'c': 'ok'}})
                del f.active['subscription']
                next_task = f.claim('subscription')
                self.assertEqual(next_task['id'], '1.4')
                self.assertEqual(real(['git', 'show', next_task['base'] + ':a'], repo), 'fresh')
                self.assertEqual(fleet.Fleet(tmp).controls['laptop'], 'offline')
