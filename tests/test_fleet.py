import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sloth import fleet


class FleetTests(unittest.TestCase):
    def test_parallel_takeover_and_dependent_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            f.online.update(dict.fromkeys(fleet.LANES, True))
            (f.home / fleet.GATED['laptop']).touch()
            exploration = f.claim('subscription')
            self.assertEqual(exploration['id'], 'explore')
            f.finish('subscription', exploration, {'exploration': 'Options and tradeoffs'})
            del f.active['subscription']
            self.assertIsNone(f.claim('subscription'))
            f.approve(repo, *f.review(repo)[:2])
            planner = f.claim('subscription')
            self.assertEqual(planner['id'], 'plan')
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
                self.assertTrue(all(f.claim(lane) is None for lane in fleet.LANES))
                stage, revision, _ = f.review(repo)
                (repo / fleet.CHANGE / 'design.md').write_text('Updated design')
                with self.assertRaisesRegex(ValueError, 'Review has changed'):
                    f.approve(repo, stage, revision)
                f.approve(repo, *f.review(repo)[:2])
                self.assertIsNone(fleet.Fleet(tmp).review(repo))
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

    def test_kiro_cli_probe_manual_route_and_acceptance(self):
        from sloth import fleet_service
        # Discovery/probe: present binary returns its path; absent binary raises.
        with patch.object(fleet_service, 'run', lambda *a, **k: ''):
            self.assertEqual(fleet_service.detect('kiro-cli', {'bin': '/fake/kiro'}), '/fake/kiro')
        def absent(*a, **k):
            raise ValueError('not found')
        with patch.object(fleet_service, 'run', absent):
            with self.assertRaises(ValueError):
                fleet_service.detect('kiro-cli', {'bin': '/fake/kiro'})

        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            f.online.update(dict.fromkeys(fleet.LANES, True))
            exploration = f.claim('subscription')
            f.finish('subscription', exploration, {'exploration': 'Options and tradeoffs'})
            del f.active['subscription']
            f.approve(repo, *f.review(repo)[:2])
            planner = f.claim('subscription')
            tasks = [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'], check=['true'])]
            real = fleet.run
            def command(args, cwd, **kw):
                if args[0] not in ('openspec', 'podman'):
                    return real(args, cwd, **kw)
            with patch.object(fleet, 'run', command), patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
                f.finish('subscription', planner, dict(tasks=tasks, spec='spec', proposal='p', design='d'))
                del f.active['subscription']
                f.approve(repo, *f.review(repo)[:2])
                # Manual routing: pin 1.1 to kiro-cli; ladder lanes skip it, kiro-cli claims it.
                f.online['kiro-cli'] = True
                f.assign('demo', '1.1', 'kiro-cli')
                self.assertIsNone(f.claim('laptop'))
                attempt = f.claim('kiro-cli')
                self.assertEqual(attempt['id'], '1.1')
                # Subprocess argv: prompt passed as the chat [INPUT] positional, answer
                # captured from stdout (kiro-cli 2.37.0 has no exec subcommand / output file).
                captured = {}
                def kiro_run(args, cwd, **kw):
                    if args[0] == '/fake/kiro':
                        captured['args'] = args
                        return '{"files": {"a": "ok"}}'
                    return real(args, cwd, **kw)
                cfg = {'bin': '/fake/kiro', 'args': ['chat', '--trust-all-tools', '--no-interactive']}
                with patch.object(fleet_service, 'run', kiro_run):
                    result = fleet_service.generate(f, 'kiro-cli', cfg, '/fake/kiro', attempt)
                self.assertEqual(captured['args'][:4],
                                 ['/fake/kiro', 'chat', '--trust-all-tools', '--no-interactive'])
                self.assertTrue(captured['args'][-1].startswith('Implement the assigned task'))
                self.assertEqual(result, {'files': {'a': 'ok'}})
                # Acceptance parity: result flows through the same path, marking the checkbox.
                f.finish('kiro-cli', attempt, result)
            self.assertIn('- [x] 1.1', (repo / fleet.CHANGE / 'tasks.md').read_text())

    def test_import_preserves_source_history_on_separate_branch(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'imports/demo'
            change = source / 'openspec/changes/active'
            change.mkdir(parents=True)
            (change / 'tasks.md').write_text('- [x] 1.1 Done\n- [ ] 7.2 Remaining')
            fleet.run(['git', 'init', '-b', 'main'], source)
            fleet.run(['git', 'add', '.'], source)
            fleet.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                      'commit', '-m', 'Existing work'], source)
            f = fleet.Fleet(root / 'projects')
            f.import_project('demo/active')
            repo = f.repo('demo')
            self.assertEqual(fleet.run(['git', 'branch', '--show-current'], repo), 'sloth/demo')
            self.assertEqual(fleet.run(['git', 'rev-parse', 'HEAD^'], repo),
                             fleet.run(['git', 'rev-parse', 'HEAD'], source))
            f.online['subscription'] = True
            attempt = f.claim('subscription')
            self.assertEqual(attempt['id'], 'dispatch')
            with self.assertRaisesRegex(ValueError, 'original ID'):
                f.finish('subscription', attempt, {'tasks': [{'id': '1.1'}]})
            # Failed attempts keep their worktree; a retry gets its own token.
            del f.active['subscription']
            attempt = f.claim('subscription')
            f.finish('subscription', attempt, {'tasks': [
                dict(id='7.2', floor=1, deps=[], read=[], edit=[], check=['true'], evidence='Inspect tests')]})
            del f.active['subscription']
            self.assertIsNone(f.claim('subscription'))
            stage, revision, docs = f.review(repo)
            self.assertEqual(stage, 'dispatch')
            self.assertIn('- [x] 1.1 Done', docs['tasks.md'])
            f.approve(repo, stage, revision)
            self.assertEqual(list(f.tasks(repo)), ['7.2'])
            work = f.claim('subscription')
            real = fleet.run
            def checked(args, cwd, **kw):
                if args[0] != 'podman':
                    return real(args, cwd, **kw)
                self.assertEqual(args[-1], 'true')
            with patch.object(fleet, 'run', checked), patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
                f.finish('subscription', work, {'files': {}})
            self.assertIn('- [x] 7.2 Remaining', fleet.import_checklist(repo).read_text())
            self.assertFalse(f.tasks(repo))
            self.assertFalse((repo / fleet.CHANGE).exists())
            self.assertFalse(f.import_choices())

    def test_laptop_availability_gates_new_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'imports/demo'
            change = source / 'openspec/changes/active'
            change.mkdir(parents=True)
            (change / 'tasks.md').write_text('- [ ] 1.1 Routine work')
            fleet.run(['git', 'init', '-b', 'main'], source)
            fleet.run(['git', 'add', '.'], source)
            fleet.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                      'commit', '-m', 'Work'], source)
            f = fleet.Fleet(root / 'projects')
            f.import_project('demo/active')
            repo = f.repo('demo')
            f.online.update(dict.fromkeys(fleet.LANES, True))
            dispatch = f.claim('subscription')
            f.finish('subscription', dispatch, {'tasks': [
                dict(id='1.1', floor=1, deps=[], read=[], edit=[], check=['true'],
                     evidence='Routine')]})
            del f.active['subscription']
            f.approve(repo, *f.review(repo)[:2])
            self.assertEqual(list(f.tasks(repo)), ['1.1'])
            flag = f.home / fleet.GATED['laptop']
            # A reachable endpoint is not enough: without the flag the lane stays unavailable
            # for new work, even though it meets the task's floor.
            self.assertFalse(f.available('laptop'))
            self.assertIsNone(f.claim('laptop'))
            # Ungated lanes ignore the signal.
            self.assertTrue(f.available('jarlaxle'))
            # Toggling availability on makes the lane eligible for new work.
            flag.touch()
            self.assertTrue(f.available('laptop'))
            claimed = f.claim('laptop')
            self.assertEqual(claimed['id'], '1.1')
            # Toggling back off blocks further claims but leaves the in-flight attempt running.
            flag.unlink()
            self.assertFalse(f.available('laptop'))
            self.assertEqual(f.active['laptop'], claimed)
            del f.active['laptop']
            self.assertIsNone(f.claim('laptop'))

    def test_toggle_script_flips_flag_and_lane_control(self):
        script = Path(__file__).resolve().parents[1] / 'deploy' / 'sloth-laptop-available'
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            home = root / 'fleet-home'
            (home / 'projects').mkdir(parents=True)
            flag = home / 'laptop.available'
            requests = home / 'projects' / 'control-requests'
            # Stub ssh so the remote commands run against a local fleet home, and stub
            # systemctl so the GPU unit management is observable without real units.
            calls = root / 'systemctl.log'
            (bin_dir / 'ssh').write_text(
                '#!/usr/bin/env bash\n'
                'while [[ "$1" == -* ]]; do [[ "$1" == -o ]] && shift; shift; done\n'
                'shift\nexec bash -c "$*"\n')
            (bin_dir / 'systemctl').write_text(
                f'#!/usr/bin/env bash\necho "$@" >> {calls}\n')
            (bin_dir / 'notify-send').write_text('#!/usr/bin/env bash\nexit 0\n')
            for name in ('ssh', 'systemctl', 'notify-send'):
                (bin_dir / name).chmod(0o755)
            # The lane control request runs `python3 -m sloth.fleet_service control ...`
            # from the repo checkout, writing into the stubbed fleet home.
            env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}',
                       HOME=str(root), PYTHONPATH=str(repo_root),
                       SLOTH_HOST='stub', SLOTH_FLAG=str(flag),
                       SLOTH_APP_DIR=str(repo_root), SLOTH_HOME='fleet-home')

            def run_toggle(action):
                return subprocess.run([str(script), action], env=env, capture_output=True,
                                      text=True, check=True)

            self.assertFalse(flag.exists())
            # On: flag present and the lane control request is `enabled`.
            run_toggle('on')
            self.assertTrue(flag.exists())
            self.assertEqual((requests / 'laptop').read_text(), '"enabled"')
            # Off: flag removed and the lane control request flips to `offline` so the
            # coordinator cancels the in-flight laptop attempt rather than draining.
            run_toggle('toggle')
            self.assertFalse(flag.exists())
            self.assertEqual((requests / 'laptop').read_text(), '"offline"')
            run_toggle('toggle')
            self.assertTrue(flag.exists())
            self.assertEqual((requests / 'laptop').read_text(), '"enabled"')
            run_toggle('off')
            self.assertFalse(flag.exists())
            self.assertEqual((requests / 'laptop').read_text(), '"offline"')
            log = calls.read_text()
            self.assertIn('start sloth-laptop-model', log)
            self.assertIn('stop sloth-laptop-model', log)

    def test_apply_requests_sets_lane_offline_and_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            attempt = {'project': 'demo', 'id': '1.1'}
            f.active['laptop'] = attempt
            # Availability-off queues an offline request; applying it pops the in-flight
            # attempt (so leased_generation supersedes and SIGKILLs it) and persists the mode.
            f.request_control('laptop', 'offline')
            f.apply_requests()
            self.assertNotIn('laptop', f.active)
            self.assertEqual(f.controls['laptop'], 'offline')
            self.assertEqual(fleet.Fleet(tmp).controls['laptop'], 'offline')
            # The request file is consumed, and availability-on restores `enabled`.
            self.assertFalse((f.home / 'control-requests' / 'laptop').exists())
            f.request_control('laptop', 'enabled')
            f.apply_requests()
            self.assertEqual(f.controls['laptop'], 'enabled')
            with self.assertRaises(ValueError):
                f.request_control('laptop', 'bogus')

    def test_write_is_atomic_and_fsynced(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'controls.json'
            synced = []
            real_fsync = os.fsync
            with patch.object(fleet.os, 'fsync', lambda fd: (synced.append(fd), real_fsync(fd))[1]):
                fleet.write(path, {'laptop': 'offline'})
            # Content is written correctly, the temp file is gone, and both the file and
            # its containing directory were fsynced for durability across a hard sleep.
            self.assertEqual(path.read_text(), '{\n  "laptop": "offline"\n}')
            self.assertFalse(path.with_suffix('.tmp').exists())
            self.assertEqual(len(synced), 2)

    def test_startup_gc_reaps_orphaned_attempt_worktrees(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            base = fleet.run(['git', 'rev-parse', 'HEAD'], repo)
            attempts = f.home / '.attempts'
            attempts.mkdir()
            orphan = attempts / 'orphan'
            live = attempts / 'live'
            fleet.run(['git', 'worktree', 'add', '--detach', str(orphan), base], repo)
            fleet.run(['git', 'worktree', 'add', '--detach', str(live), base], repo)
            # One attempt is still referenced as active; the other is orphaned.
            f.active['jarlaxle'] = {'token': 'live'}
            f.gc_attempts()
            self.assertFalse(orphan.exists())
            self.assertTrue(live.exists())
            # The live project repo is untouched and git metadata stays consistent.
            self.assertEqual(fleet.run(['git', 'rev-parse', 'HEAD'], repo), base)
            worktrees = fleet.run(['git', 'worktree', 'list', '--porcelain'], repo)
            self.assertIn(str(live), worktrees)
            self.assertNotIn(str(orphan), worktrees)
