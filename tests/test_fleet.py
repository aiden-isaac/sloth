import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from sloth import fleet


@contextlib.contextmanager
def stubbed(calls=None):
    """Stub the openspec and podman calls the way every fleet test does, keeping real git."""
    real = fleet.run
    def command(args, cwd, **kw):
        if args[0] in (fleet.OPENSPEC, 'podman'):
            if calls is not None:
                calls.append(args)
            return
        return real(args, cwd, **kw)
    with patch.object(fleet, 'run', command), patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
        yield


def planned(f, tasks, calls=None):
    """Drive a fresh project through both review gates so `tasks` are claimable."""
    f.create('demo', 'demo')
    repo = f.repo('demo')
    f.online.update(dict.fromkeys(fleet.ALL_LANES, True))
    (f.home / fleet.GATED['laptop']).touch()
    exploration = f.claim('subscription')
    f.finish('subscription', exploration, {'exploration': 'Options and tradeoffs'})
    del f.active['subscription']
    f.approve(repo, *f.review(repo)[:2])
    planner = f.claim('subscription')
    with stubbed(calls):
        f.finish('subscription', planner, dict(tasks=tasks, spec='spec', proposal='p', design='d'))
    del f.active['subscription']
    f.approve(repo, *f.review(repo)[:2])
    return repo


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
            with stubbed():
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
                self.assertEqual(fleet.run(['git', 'show', next_task['base'] + ':a'], repo), 'fresh')
                self.assertEqual(fleet.Fleet(tmp).controls['laptop'], 'offline')

    def test_kiro_cli_probe_manual_route_and_acceptance(self):
        from sloth import fleet_service
        # Discovery/probe: present binary returns its path; absent binary raises. The
        # probe runs in the coordinator's projects directory, never at the filesystem root.
        probed = {}
        def present(args, cwd, **kw):
            probed['cwd'] = str(cwd)
            return ''
        with patch.object(fleet_service, 'run', present):
            self.assertEqual(fleet_service.detect('kiro-cli', {'bin': '/fake/kiro'}, '/srv/projects'),
                             '/fake/kiro')
        self.assertEqual(probed['cwd'], '/srv/projects')
        def absent(*a, **k):
            raise ValueError('not found')
        with patch.object(fleet_service, 'run', absent):
            with self.assertRaises(ValueError):
                fleet_service.detect('kiro-cli', {'bin': '/fake/kiro'}, '/srv/projects')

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
            with stubbed():
                f.finish('subscription', planner, dict(tasks=tasks, spec='spec', proposal='p', design='d'))
                del f.active['subscription']
                f.approve(repo, *f.review(repo)[:2])
                # Manual routing: pin 1.1 to kiro-cli; ladder lanes skip it, kiro-cli claims it.
                f.online['kiro-cli'] = True
                f.assign('demo', '1.1', 'kiro-cli')
                self.assertIsNone(f.claim('laptop'))
                attempt = f.claim('kiro-cli')
                self.assertEqual(attempt['id'], '1.1')
                # Subprocess argv: prompt passed as the chat [INPUT] positional (kiro-cli
                # 2.37.0 has no exec subcommand / output file). An implementation task is
                # agentic, so the agent edits in place and the sentinel replaces a files
                # dict; --trust-all-tools makes the working directory the whole of its
                # reach, so that directory is the attempt worktree and nothing else.
                captured = {}
                def kiro_run(args, cwd, **kw):
                    captured['args'], captured['cwd'] = args, str(cwd)
                    (Path(cwd) / 'a').write_text('ok')
                    return '', '', 0
                cfg = {'bin': '/fake/kiro', 'args': ['chat', '--trust-all-tools', '--no-interactive']}
                with patch.object(fleet_service, 'provider_run', kiro_run):
                    result = fleet_service.generate(f, 'kiro-cli', cfg, '/fake/kiro', attempt)
                self.assertEqual(captured['args'][:4],
                                 ['/fake/kiro', 'chat', '--trust-all-tools', '--no-interactive'])
                self.assertTrue(captured['args'][-1].startswith('Implement the assigned task'))
                self.assertEqual(captured['cwd'], str(f.home / '.attempts' / attempt['token']))
                self.assertEqual(result, {'edited': True})
                # Acceptance parity: the diff flows through the same path, marking the checkbox.
                f.finish('kiro-cli', attempt, result)
            self.assertIn('- [x] 1.1', (repo / fleet.CHANGE / 'tasks.md').read_text())
            self.assertEqual(fleet.run(['git', 'show', 'HEAD:a'], repo), 'ok')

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
            ssh_log = root / 'ssh.log'
            (bin_dir / 'ssh').write_text(
                '#!/usr/bin/env bash\n'
                'while [[ "$1" == -* ]]; do [[ "$1" == -o ]] && shift; shift; done\n'
                f'shift\necho "$*" >> {ssh_log}\nexec bash -c "$*"\n')
            (bin_dir / 'systemctl').write_text(
                '#!/usr/bin/env bash\n'
                f'echo "$@ flag=$(test -e {flag} && echo on || echo off)" >> {calls}\n')
            (bin_dir / 'notify-send').write_text('#!/usr/bin/env bash\nexit 0\n')
            for name in ('ssh', 'systemctl', 'notify-send'):
                (bin_dir / name).chmod(0o755)
            # The lane control request runs `python3 -m sloth.fleet_service control ...`
            # from the repo checkout, writing into the stubbed fleet home. No coordinator
            # is running, so the `off` path's confirmation always times out here.
            env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}',
                       HOME=str(root), PYTHONPATH=str(repo_root),
                       SLOTH_HOST='stub', SLOTH_FLAG=str(flag),
                       SLOTH_APP_DIR=str(repo_root), SLOTH_HOME='fleet-home',
                       SLOTH_CONTROL_WAIT='0.25')

            def run_toggle(action):
                ssh_log.write_text('')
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
            result = run_toggle('off')
            self.assertFalse(flag.exists())
            self.assertEqual((requests / 'laptop').read_text(), '"offline"')
            # Off ordering: request the lane control, wait for the coordinator to confirm
            # it, only then remove the flag and stop the model unit.
            steps = ssh_log.read_text().splitlines()
            request = next(i for i, s in enumerate(steps) if 'control laptop offline' in s)
            removal = next(i for i, s in enumerate(steps) if 'rm -f' in s)
            self.assertIn('--wait 0.25', steps[request])
            self.assertLess(request, removal)
            # An unconfirmed request warns loudly but still releases the GPU.
            self.assertIn('not confirmed', result.stderr)
            log = calls.read_text()
            self.assertIn('start sloth-laptop-model flag=off', log)
            self.assertIn('stop sloth-laptop-model flag=off', log)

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
        from sloth import fleet_service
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
            # A second project whose worktree metadata git cannot read at all, sorting
            # before the healthy one so the sweep has to survive it to reach the orphan.
            broken = f.repo('broken')
            f.create('broken', 'broken')
            shutil.rmtree(broken / '.git')
            (broken / '.git').write_text('gitdir: /nonexistent\n')
            # One attempt is still referenced as active; the other is orphaned.
            f.active['jarlaxle'] = {'token': 'live'}
            f.gc_attempts()
            self.assertFalse(orphan.exists())
            self.assertTrue(live.exists())
            self.assertIn('broken', f.gc_errors)
            # The live project repo is untouched and git metadata stays consistent.
            self.assertEqual(fleet.run(['git', 'rev-parse', 'HEAD'], repo), base)
            worktrees = fleet.run(['git', 'worktree', 'list', '--porcelain'], repo)
            self.assertIn(str(live), worktrees)
            self.assertNotIn(str(orphan), worktrees)
            # A sweep that fails outright is recorded rather than raised, so a broken
            # fleet home cannot keep serve() from starting.
            def unreadable(*a, **kw):
                raise OSError('worktree metadata unreadable')
            with patch.object(f, 'gc_attempts', unreadable):
                fleet_service.sweep_attempts(f)
            self.assertIn('worktree metadata unreadable', f.gc_errors['sweep'])
            # Both failures are on the dashboard: a project that silently stopped being
            # swept would pile up worktrees on a host that never reboots.
            row = fleet_service.sweep_label('broken', f.gc_errors['broken'])
            self.assertIn('attempt sweep failed · broken · ', row)
            self.assertIn('&#x27;', fleet_service.sweep_label('broken', "git: 'worktree'"))
            self.assertNotIn("'worktree'", fleet_service.sweep_label('broken', "git: 'worktree'"))

    def test_attempt_ledger_caps_failures_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            self.assertEqual(f.attempt_state(repo), {})
            # Three distinct failures: the third reaches the cap and quarantines the task
            # with the reason still readable for the owner.
            for number in (1, 2, 3):
                self.assertEqual(f.record_attempt(repo, '1.1'), number)
                entry = f.fail_attempt(repo, '1.1', 'failed', f'check exited {number}\n  twice')
                self.assertEqual(entry.get('quarantined', False), number == fleet.ATTEMPT_CAP)
            self.assertEqual(entry['reason'], 'check exited 3 twice')
            self.assertEqual(entry['kind'], 'failed')
            self.assertEqual(entry['count'], 3)
            # A repeated identical signature quarantines on the second failure instead.
            f.record_attempt(repo, '1.2')
            self.assertNotIn('quarantined', f.fail_attempt(repo, '1.2', 'failed', 'same'))
            f.record_attempt(repo, '1.2')
            self.assertTrue(f.fail_attempt(repo, '1.2', 'failed', 'same')['quarantined'])
            self.assertEqual(f.attempt_state(repo)['1.2']['count'], 2)
            # Releasing an attempt does not consume it.
            self.assertEqual(f.record_attempt(repo, '1.3'), 1)
            f.release_attempt(repo, '1.3', 'availability withdrawn')
            self.assertEqual(f.attempt_state(repo)['1.3']['count'], 0)
            self.assertEqual(f.record_attempt(repo, '1.3'), 1)
            # The ledger is committed, so a restarted coordinator reads the same state.
            self.assertEqual(fleet.Fleet(tmp).attempt_state(repo), f.attempt_state(repo))
            self.assertFalse(fleet.run(['git', 'status', '--porcelain'], repo))

    def test_quarantine_blocks_every_lane_and_acceptance_clears_the_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'], check=['true']),
                               dict(title='Make b', floor=1, deps=['1.1'], read=['a'], edit=['b'], check=['true'])])
            for number, lane in enumerate(('laptop', 'jarlaxle', 'subscription'), 1):
                attempt = f.claim(lane)
                self.assertEqual((attempt['id'], attempt['attempt']), ('1.1', number))
                del f.active[lane]
                f.fail_attempt(repo, '1.1', 'failed', f'check exited {number}')
            self.assertTrue(f.attempt_state(repo)['1.1']['quarantined'])
            # The task stays in the checklist, so no lane claims it and its dependent
            # stays blocked rather than running against missing work.
            self.assertIn('1.1', f.tasks(repo))
            self.assertTrue(all(f.claim(lane) is None for lane in fleet.ALL_LANES))
            # Releasing the quarantine clears the entry and the task is claimable again.
            f.release_quarantine(repo, '1.1')
            self.assertEqual(f.attempt_state(repo), {})
            attempt = f.claim('laptop')
            self.assertEqual((attempt['id'], attempt['attempt']), ('1.1', 1))
            with stubbed():
                f.finish('laptop', attempt, {'files': {'a': 'ok'}})
            # An accepted task leaves no ledger entry behind.
            self.assertEqual(f.attempt_state(repo), {})
            self.assertEqual(fleet.Fleet(tmp).attempt_state(repo), {})
            del f.active['laptop']
            self.assertEqual(f.claim('laptop')['id'], '1.2')

    def test_cancellation_releases_the_attempt_without_recording_feedback(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'], check=['true'])])
            attempt = f.claim('laptop')
            # Availability withdrawn mid-attempt: the generation dies with a connection
            # error that says nothing about the task.
            (f.home / fleet.GATED['laptop']).unlink()
            def dropped(*a, **kw):
                raise ConnectionResetError('connection reset by peer')
            with patch.object(fleet_service, 'leased_generation', dropped):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', attempt)
            self.assertEqual(f.feedback, {})
            self.assertEqual(f.lane_state, {})
            self.assertEqual(f.attempt_state(repo)['1.1']['count'], 0)
            self.assertIn('connection reset', f.cancelled['laptop'])
            self.assertNotIn('laptop', f.active)
            # A genuine failure of a live lane does record feedback, a cooldown and an attempt.
            (f.home / fleet.GATED['laptop']).touch()
            attempt = f.claim('laptop')
            def failed(*a, **kw):
                raise ValueError('acceptance check exited 1')
            with patch.object(fleet_service, 'leased_generation', failed):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', attempt)
            self.assertIn('acceptance check exited 1', f.feedback['demo', '1.1'])
            self.assertGreater(f.lane_state['laptop']['until'], time.monotonic())
            self.assertEqual(f.lane_state['laptop']['kind'], 'transient')
            entry = f.attempt_state(repo)['1.1']
            self.assertEqual((entry['count'], entry['kind']), (1, 'failed'))
            self.assertIn('acceptance check exited 1', entry['reason'])

    def test_quarantine_row_escapes_its_reason(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            f.record_attempt(repo, '1.1')
            reason = '<script>alert("1")</script> failed'
            f.fail_attempt(repo, '1.1', 'failed', reason)
            entry = f.fail_attempt(repo, '1.1', 'failed', reason)
            self.assertTrue(entry['quarantined'])
            row = fleet_service.quarantine_label('1.1', {'title': 'Make a'}, entry)
            self.assertIn('1.1 Make a · quarantined · failed · ', row)
            self.assertIn('attempt 1/3', row)
            self.assertIn('&lt;script&gt;', row)
            self.assertNotIn('<script>', row)

    def test_provider_failures_classify_on_structured_tokens(self):
        from sloth import fleet_service
        # One hand-written event line per documented token, in the shape each provider
        # emits it: codex error codes on its `--json` stream, kiro-cli's AWS-shaped error
        # on its `stream-json` stream. No provider is called and no quota is provoked.
        cases = [
            ('{"type":"error","error":{"code":"usage_limit_reached","message":"You have hit your usage limit"}}', 'quota_exhausted'),
            ('{"type":"error","error":{"code":"quota_exceeded"}}', 'quota_exhausted'),
            ('{"type":"error","error":{"code":"usage_not_included"}}', 'quota_exhausted'),
            ('{"type":"error","error":{"code":"rate_limit_exceeded"}}', 'rate_limited'),
            ('{"type":"error","error":{"code":"retry_limit"}}', 'rate_limited'),
            ('{"type":"error","error":{"code":"refresh_token_failed"}}', 'auth_expired'),
            ('{"type":"error","error":{"code":"connection_failed"}}', 'transient'),
            ('{"error":{"name":"ThrottlingError","reason":"MONTHLY_REQUEST_COUNT","message":"limit"}}', 'quota_exhausted'),
            ('{"error":{"name":"ThrottlingError","reason":"DailyRequestCount"}}', 'quota_exhausted'),
            ('{"error":{"name":"ThrottlingError","reason":"InsufficientModelCapacity"}}', 'rate_limited'),
            ('{"type":"error","error":{"code":"internal_agent_died"}}', 'transient'),
        ]
        for line, kind in cases:
            with self.subTest(token=line):
                stream = '{"type":"thread.started"}\nnot json at all\n' + line + '\n'
                self.assertEqual(fleet_service.classify(stream, '', 1), kind)
                # The same event on stderr classifies identically.
                self.assertEqual(fleet_service.classify('', line, 1), kind)
        # Prose is never classified, however suggestive it reads, because the same words
        # appear in ordinary model output.
        self.assertEqual(fleet_service.classify("You've hit your usage limit\n", '', 1), 'transient')
        # A clean exit is not a failure at all.
        self.assertIsNone(fleet_service.classify(cases[0][0], '', 0))

    def test_quota_exhaustion_parks_the_lane_and_releases_the_attempt(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'], check=['true'])])
            attempt = f.claim('subscription')
            self.assertEqual((attempt['id'], attempt['attempt']), ('1.1', 1))
            def spent(*a, **kw):
                raise fleet_service.ProviderError('quota_exhausted', 'usage_limit_reached')
            with patch.object(fleet_service, 'leased_generation', spent):
                fleet_service.attempt_worker(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            # A spent subscription is the provider's fault: the next prompt learns nothing
            # from it, the attempt goes back, and the window is hours rather than minutes.
            self.assertEqual(f.feedback, {})
            self.assertEqual(f.attempt_state(repo)['1.1']['count'], 0)
            state = f.lane_state['subscription']
            self.assertEqual((state['kind'], state['strikes']), ('quota_exhausted', 1))
            self.assertGreater(state['until'] - time.monotonic(), 3500)
            # Codex login status stays green with zero quota, so the lane is reported
            # offline for the window and the floor-1 task falls through the capability
            # ladder to a local lane on a fresh count.
            self.assertIsNone(f.online['subscription'])
            self.assertIsNone(f.claim('subscription'))
            local = f.claim('laptop')
            self.assertEqual((local['id'], local['attempt']), ('1.1', 1))
            # Throttling is the task's bad luck rather than the lane's health: it consumes
            # the attempt, teaches the next prompt and leaves the lane online.
            def throttled(*a, **kw):
                raise fleet_service.ProviderError('rate_limited', 'rate_limit_exceeded')
            with patch.object(fleet_service, 'leased_generation', throttled):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', local)
            entry = f.attempt_state(repo)['1.1']
            self.assertEqual((entry['count'], entry['kind']), (1, 'rate_limited'))
            self.assertIn('rate_limit_exceeded', f.feedback['demo', '1.1'])
            self.assertTrue(f.online['laptop'])
            self.assertEqual(f.lane_state['laptop']['kind'], 'rate_limited')
            # The lane row names the class and the remaining window, and says when a human
            # is needed instead of a wait.
            fleet_service.lane_penalty(f, 'jarlaxle', 'quota_exhausted', 'spent', now=0)
            self.assertEqual(fleet_service.lane_badge(f, 'jarlaxle', now=3600 - 2880),
                             'quota exhausted · retry in 48m')
            fleet_service.lane_penalty(f, 'kiro-cli', 'auth_expired', 'logged out', now=0)
            self.assertEqual(fleet_service.lane_badge(f, 'kiro-cli', now=0),
                             'auth expired · needs login · retry in 30m')
            self.assertEqual(fleet_service.lane_badge(f, 'kiro-cli', now=1800), '')
            # Each class doubles from its own first window up to its own ceiling.
            for kind, ladder in [('quota_exhausted', [3600, 7200, 14400, 21600, 21600]),
                                 ('auth_expired', [1800, 1800]),
                                 ('rate_limited', [60, 120, 240, 480, 900, 900]),
                                 ('transient', [120, 120])]:
                with self.subTest(kind=kind):
                    f.lane_state.pop('jarlaxle', None)
                    for strikes, delay in enumerate(ladder, 1):
                        penalty = fleet_service.lane_penalty(f, 'jarlaxle', kind, 'again', now=0)
                        self.assertEqual((penalty['strikes'], penalty['until']), (strikes, delay))
                    self.assertEqual(fleet_service.lane_wait(f, 'jarlaxle', now=delay - 60), 60)
                    self.assertEqual(fleet_service.lane_wait(f, 'jarlaxle', now=delay + 1), 0)
            # A success drops the lane's backoff entry and the task's ledger entry.
            f.lane_state.pop('jarlaxle', None)
            again = f.claim('laptop')
            with stubbed(), patch.object(fleet_service, 'leased_generation',
                                         lambda *a, **kw: {'files': {'a': 'ok'}}):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', again)
            self.assertNotIn('laptop', f.lane_state)
            self.assertEqual(f.attempt_state(repo), {})

    def test_provider_argv_carries_structured_event_flags(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            f.online.update(dict.fromkeys(fleet.LANES, True))
            attempt = f.claim('subscription')
            self.assertEqual(attempt['id'], 'explore')
            captured = {}
            def codex_run(args, cwd, **kw):
                captured['args'] = args
                Path(args[args.index('-o') + 1]).write_text('{"exploration": "Options"}')
                return '', '', 0
            with patch.object(fleet_service, 'provider_run', codex_run):
                result = fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            # --json makes stdout a JSONL event stream so a failure carries a code, while
            # -o still delivers the final message the oracle stages parse. A planning stage
            # is an oracle on every lane, so it keeps the read-only sandbox.
            self.assertIn('--json', captured['args'])
            self.assertIn('-o', captured['args'])
            self.assertEqual(captured['args'][captured['args'].index('-s') + 1], 'read-only')
            self.assertEqual(result, {'exploration': 'Options'})
            # A non-zero exit raises the classified class instead of an opaque stderr tail.
            def spent(args, cwd, **kw):
                return '{"type":"error","error":{"code":"usage_limit_reached"}}\n', '', 1
            with patch.object(fleet_service, 'provider_run', spent):
                with self.assertRaises(fleet_service.ProviderError) as caught:
                    fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            self.assertEqual(caught.exception.kind, 'quota_exhausted')
        # The documented kiro-cli invocation asks for the same machine-readable stream.
        config = Path(__file__).resolve().parents[1] / 'deploy' / 'fleet-jarlaxle.json'
        self.assertEqual(json.loads(config.read_text())['kiro-cli']['args'][-2:],
                         ['--output-format', 'stream-json'])

    def test_generation_is_confined_to_the_attempt_worktree(self):
        from sloth import fleet_service
        # Every provider invocation, at every stage and on every lane, runs with the
        # attempt's own worktree as its working directory. The kiro-cli branch used to
        # fall back to '/' for an ordinary implementation task, which rooted a
        # trusted-tools agent at the filesystem root, and both frontier branches used the
        # live project repository for an imported project's planning stages.
        answer = json.dumps({'exploration': 'Options', 'tasks': [], 'files': {}})
        cwds = []
        real = fleet_service.run
        def service_run(args, cwd, **kw):
            return json.dumps({'template': 'stub'}) if args[0] == fleet.OPENSPEC else real(args, cwd, **kw)
        def provider(args, cwd, **kw):
            cwds.append(str(cwd))
            if '-o' in args:
                Path(args[args.index('-o') + 1]).write_text(answer)
                return '', '', 0
            return answer, '', 0
        bodies = []
        def completion(cfg, route, body=None):
            bodies.append(body)
            return {'choices': [{'message': {'content': answer}}]}
        frontier = [('subscription', {}), ('kiro-cli', {'bin': '/fake/kiro', 'args': ['chat']})]
        def generate_on(f, attempt, lanes):
            with patch.object(fleet_service, 'provider_run', provider), \
                 patch.object(fleet_service, 'run', service_run), \
                 patch.object(fleet_service, 'endpoint', completion), \
                 patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
                for lane, cfg in lanes:
                    fleet_service.generate(f, lane, cfg, 'model', attempt)

        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            f.create('demo', 'demo')
            repo = f.repo('demo')
            f.online.update(dict.fromkeys(fleet.ALL_LANES, True))
            (f.home / fleet.GATED['laptop']).touch()
            explore = f.claim('subscription')
            generate_on(f, explore, frontier)
            f.finish('subscription', explore, {'exploration': 'Options'})
            del f.active['subscription']
            f.approve(repo, *f.review(repo)[:2])
            plan = f.claim('subscription')
            generate_on(f, plan, frontier)
            with stubbed():
                f.finish('subscription', plan, dict(spec='spec', proposal='p', design='d', tasks=[
                    dict(title='Make a', floor=1, deps=[], read=[], edit=['a'], check=['true'])]))
            del f.active['subscription']
            f.approve(repo, *f.review(repo)[:2])
            work = f.claim('laptop')
            generate_on(f, work, [*frontier, ('laptop', {}), ('jarlaxle', {})])
            # A local lane has no working directory to confine: it is an HTTP oracle. The
            # laptop keeps today's schema-constrained contract, and jarlaxle's is left
            # alone until someone verifies its server accepts response_format.
            self.assertEqual(len(bodies), 2)
            self.assertIn('response_format', bodies[0])
            self.assertNotIn('response_format', bodies[1])
            self.assertTrue(bodies[0]['messages'][0]['content'].endswith('/no_think'))
            self.assertIs(bodies[0]['chat_template_kwargs']['enable_thinking'], False)
            tokens = {explore['token'], plan['token'], work['token']}
            self.assertEqual(len(cwds), 6)
            for cwd in cwds:
                self.assertNotIn(cwd, ('/', str(repo)))
                self.assertEqual(Path(cwd).parent, f.home / '.attempts')
                self.assertIn(Path(cwd).name, tokens)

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
            f.online.update(dict.fromkeys(fleet.ALL_LANES, True))
            dispatch = f.claim('subscription')
            self.assertEqual(dispatch['id'], 'dispatch')
            # An imported project is the case where a planning stage used to be handed the
            # live checkout, outside the worktree and fast-forward-merge discipline.
            del cwds[:]
            generate_on(f, dispatch, frontier)
            self.assertEqual(len(cwds), 2)
            for cwd in cwds:
                self.assertNotIn(cwd, ('/', str(f.repo('demo'))))
                self.assertEqual(Path(cwd), f.home / '.attempts' / dispatch['token'])

    def test_agentic_frontier_attempt_edits_in_place_and_stays_in_scope(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=3, deps=[], read=[], edit=['a'], check=['true']),
                               dict(title='Make b', floor=3, deps=[], read=[], edit=['b'], check=['true'])])
            attempt = f.claim('subscription')
            self.assertEqual(attempt['id'], '1.1')
            argv = {}
            def agent(args, cwd, **kw):
                argv['args'], argv['cwd'] = args, str(cwd)
                (Path(cwd) / 'a').write_text('written in place')
                scratch = Path(cwd) / '.codex' / 'sessions'
                scratch.mkdir(parents=True)
                (scratch / 'rollout.jsonl').write_text('{}\n')
                return '', '', 0
            with patch.object(fleet_service, 'provider_run', agent):
                result = fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            # Decision D2's flags, and nothing that would trade the provider's own sandbox
            # away: the agent is confined to a throwaway worktree, so the second layer is
            # free, and the approval policy is pinned because nobody is there to answer.
            self.assertEqual(argv['args'][argv['args'].index('-s') + 1], 'workspace-write')
            self.assertIn('approval_policy="never"', argv['args'])
            for flag in ('read-only', '-o', '--yolo', 'danger-full-access', '-a',
                         '--ask-for-approval', '--dangerously-bypass-approvals-and-sandbox'):
                self.assertNotIn(flag, argv['args'])
            self.assertEqual(argv['cwd'], str(f.home / '.attempts' / attempt['token']))
            # The agent wrote the bytes itself, so there is no files dict to apply: the
            # sentinel sends the harness to the diff that is already there, and the
            # provider's own scratch directory is not an edit.
            self.assertEqual(result, {'edited': True})
            with stubbed():
                f.finish('subscription', attempt, result)
            self.assertIn('- [x] 1.1', (repo / fleet.CHANGE / 'tasks.md').read_text())
            self.assertEqual(fleet.run(['git', 'show', 'HEAD:a'], repo), 'written in place')
            self.assertNotIn('.codex', fleet.run(['git', 'ls-files'], repo))
            self.assertEqual(f.attempt_state(repo), {})
            del f.active['subscription']
            stray = f.claim('subscription')
            self.assertEqual((stray['id'], stray['attempt']), ('1.2', 1))
            def wanderer(args, cwd, **kw):
                (Path(cwd) / 'b').write_text('in scope')
                (Path(cwd) / 'elsewhere.py').write_text('out of scope')
                # A trusted-tools agent can run git however firmly the prompt forbids it,
                # so it commits its own work here: the scope check has to compare against
                # the attempt's immutable base, because against the worktree's HEAD this
                # reads as an empty diff and the rebase would replay it unexamined.
                fleet.run(['git', 'add', '-A'], cwd)
                fleet.run(['git', 'commit', '-m', 'Agent commit'], cwd)
                return '', '', 0
            with patch.object(fleet_service, 'provider_run', wanderer):
                result = fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', stray)
            with stubbed(), patch.object(fleet_service, 'leased_generation', lambda *a, **kw: result):
                fleet_service.attempt_worker(f, 'subscription', {}, 'gpt-6.2-sol', stray)
            # A stray edit is an ordinary task-attributable failure: nothing is merged, the
            # checkbox stays open, and exactly one of the three attempts is consumed.
            entry = f.attempt_state(repo)['1.2']
            self.assertEqual(entry['count'], 1)
            self.assertIn('Edit outside declared scope: elsewhere.py', entry['reason'])
            self.assertIn('Edit outside declared scope', f.feedback['demo', '1.2'])
            self.assertNotIn('- [x] 1.2', (repo / fleet.CHANGE / 'tasks.md').read_text())
            log = fleet.run(['git', 'log', '--oneline'], repo)
            self.assertNotIn('Accept 1.2', log)
            self.assertNotIn('Implement 1.2', log)
            tracked = fleet.run(['git', 'ls-files'], repo)
            self.assertNotIn('elsewhere.py', tracked)
            self.assertNotIn('b', tracked.splitlines())

    def test_attempt_without_a_diff_fails_instead_of_ticking_the_box(self):
        from sloth import fleet_service
        # A frontier lane reports only that it ran, so an exit-zero run that wrote nothing
        # would otherwise reach the acceptance check with an unchanged tree, and a check
        # that passes there ticks the checkbox and releases the dependents with no work.
        def idle(args, cwd, **kw):
            return '', '', 0
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=3, deps=[], read=[], edit=['a'],
                                    check=['true'])])
            attempt = f.claim('subscription')
            with patch.object(fleet_service, 'provider_run', idle):
                result = fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            self.assertEqual(result, {'edited': True})
            with stubbed(), patch.object(fleet_service, 'leased_generation', lambda *a, **kw: result):
                fleet_service.attempt_worker(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            entry = f.attempt_state(repo)['1.1']
            self.assertEqual(entry['count'], 1)
            self.assertIn('wrote nothing in the declared edit scope', entry['reason'])
            self.assertNotIn('- [x] 1.1', (repo / fleet.CHANGE / 'tasks.md').read_text())
            log = fleet.run(['git', 'log', '--oneline'], repo)
            self.assertNotIn('Accept 1.1', log)
            self.assertNotIn('Implement 1.1', log)

        with tempfile.TemporaryDirectory() as tmp:
            # An oracle lane is held to the same proof, which is where the gap was: an
            # imported checklist lets a local lane answer {"files": {}} for a task that
            # declares real edit paths, and byte-identical content lands the same empty
            # diff. Verification-only work from that checklist declares no edit paths, so
            # an empty diff is the expected result there and still accepts.
            root = Path(tmp)
            source = root / 'imports/demo'
            change = source / 'openspec/changes/active'
            change.mkdir(parents=True)
            (change / 'tasks.md').write_text('- [ ] 7.1 Rewrite the module\n'
                                             '- [ ] 7.2 Verify the existing work\n')
            (source / 'a').write_text('ok')
            fleet.run(['git', 'init', '-b', 'main'], source)
            fleet.run(['git', 'add', '.'], source)
            fleet.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                      'commit', '-m', 'Work'], source)
            f = fleet.Fleet(root / 'projects')
            f.import_project('demo/active')
            repo = f.repo('demo')
            f.online['subscription'] = True
            dispatch = f.claim('subscription')
            f.finish('subscription', dispatch, {'tasks': [
                dict(id='7.1', floor=1, deps=[], read=[], edit=['a'], check=['true'],
                     evidence='The module is a stub'),
                dict(id='7.2', floor=3, deps=[], read=[], edit=[], check=['true'],
                     evidence='Inspect tests')]})
            del f.active['subscription']
            f.approve(repo, *f.review(repo)[:2])
            f.online['laptop'] = True
            (f.home / fleet.GATED['laptop']).touch()
            oracle = f.claim('laptop')
            self.assertEqual(oracle['id'], '7.1')
            for files in ({}, {'a': 'ok'}):
                with self.subTest(files=files), stubbed(), self.assertRaises(ValueError) as caught:
                    f.finish('laptop', oracle, {'files': files})
                self.assertIn('wrote nothing in the declared edit scope', str(caught.exception))
            self.assertNotIn('- [x] 7.1', fleet.import_checklist(repo).read_text())
            log = fleet.run(['git', 'log', '--oneline'], repo)
            self.assertNotIn('Accept 7.1', log)
            self.assertNotIn('Implement 7.1', log)
            # Real content from the same lane accepts, so the guard costs a working oracle
            # nothing.
            with stubbed():
                f.finish('laptop', oracle, {'files': {'a': 'rewritten'}})
            self.assertIn('- [x] 7.1', fleet.import_checklist(repo).read_text())
            self.assertEqual(fleet.run(['git', 'show', 'HEAD:a'], repo), 'rewritten')
            work = f.claim('subscription')
            self.assertEqual(work['id'], '7.2')
            with patch.object(fleet_service, 'provider_run', idle):
                result = fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', work)
            with stubbed():
                f.finish('subscription', work, result)
            self.assertIn('- [x] 7.2', fleet.import_checklist(repo).read_text())
            self.assertEqual(f.attempt_state(repo), {})

    def test_lease_expiry_penalises_the_lane_without_poisoning_the_next_prompt(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'],
                                    check=['true'])])
            attempt = f.claim('laptop')
            # A generation that spends its whole lease is killed and classified. The lease
            # is zero here, so the real child process is started and SIGKILLed before it
            # is ever handed a job: no model is called and no endpoint is touched.
            with patch.object(fleet_service, 'LEASE', 0), \
                 self.assertRaises(fleet_service.ProviderError) as caught:
                fleet_service.leased_generation(f, 'laptop', {}, 'flash', attempt)
            self.assertEqual(caught.exception.kind, 'lease_expired')
            def expired(*a, **kw):
                raise fleet_service.ProviderError('lease_expired',
                                                  'Generation lease timed out after 930s')
            with patch.object(fleet_service, 'leased_generation', expired):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', attempt)
            # The lane ran out of time rather than the work being wrong, so the next prompt
            # is told nothing and the lane cools down instead.
            self.assertEqual(f.feedback, {})
            self.assertEqual(f.lane_state['laptop']['kind'], 'lease_expired')
            self.assertGreater(f.lane_state['laptop']['until'], time.monotonic())
            entry = f.attempt_state(repo)['1.1']
            self.assertEqual((entry['count'], entry['kind']), (1, 'lease_expired'))
            # The attempt is still consumed, so a task too large for the window ends
            # quarantined for the owner to split rather than retried forever, and the row
            # names the capacity reason.
            again = f.claim('laptop')
            with patch.object(fleet_service, 'leased_generation', expired):
                fleet_service.attempt_worker(f, 'laptop', {}, 'flash', again)
            entry = f.attempt_state(repo)['1.1']
            self.assertTrue(entry['quarantined'])
            self.assertEqual(f.feedback, {})
            self.assertIn('quarantined · lease_expired',
                          fleet_service.quarantine_label('1.1', {'title': 'Make a'}, entry))
            self.assertIsNone(f.claim('laptop'))

    def test_per_project_check_image_reaches_podman_and_the_prompts(self):
        from sloth import fleet_service
        image = 'localhost/sloth-check-deckai:latest'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fleet.write(root / 'config.json', {'projects': {'demo': {'check_image': image}}})
            f = fleet.Fleet(root / 'projects')
            planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'],
                             check=['python3', '-B', '-m', 'pytest'])])
            with patch.dict('os.environ', SLOTH_CHECK_IMAGE='global'):
                # The configured image wins for the project that declares one; a project
                # without an entry still falls back to the global default.
                self.assertEqual(f.check_image('demo'), image)
                self.assertEqual(f.check_image('other'), 'global')
                attempt = f.claim('laptop')
                captured = []
                real = fleet.run
                def checked(args, cwd, **kw):
                    if args[0] != 'podman':
                        return real(args, cwd, **kw)
                    captured.append(args)
                with patch.object(fleet, 'run', checked):
                    f.finish('laptop', attempt, {'files': {'a': 'ok'}})
            self.assertEqual(captured[0][-4:], ['python3', '-B', '-m', 'pytest'])
            self.assertEqual(captured[0][-5], image)
            self.assertNotIn('global', captured[0])
        # A planner that cannot see the image invents checks the container cannot run, so
        # both prompts that invent `check` argv name it and state the confinement.
        planner = fleet.plan_prompt(image)
        self.assertIn(image, planner)
        for phrase in ('no network access', 'read-only'):
            self.assertIn(phrase, planner)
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
            fleet.write(root / 'config.json', {'projects': {'demo': {'check_image': image}}})
            f = fleet.Fleet(root / 'projects')
            f.import_project('demo/active')
            f.online['subscription'] = True
            attempt = f.claim('subscription')
            self.assertEqual(attempt['id'], 'dispatch')
            captured = {}
            def codex_run(args, cwd, **kw):
                captured['prompt'] = kw['data']
                Path(args[args.index('-o') + 1]).write_text('{"tasks": []}')
                return '', '', 0
            with patch.object(fleet_service, 'provider_run', codex_run):
                fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            self.assertIn(image, captured['prompt'])
            for phrase in ('no network access', 'read-only'):
                self.assertIn(phrase, captured['prompt'])

    def test_running_commit_prefers_git_then_the_recorded_sha(self):
        from sloth import fleet_service
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'app'
            root.mkdir()
            fleet.run(['git', 'init', '-b', 'main'], root)
            (root / 'README.md').write_text('app')
            fleet.run(['git', 'add', '.'], root)
            fleet.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost',
                       'commit', '-m', 'Deployed'], root)
            sha = fleet.run(['git', 'rev-parse', '--short', 'HEAD'], root)
            self.assertEqual(fleet.running_commit(root), sha)
            # A deployment that was edited in place is not the commit it claims to be.
            (root / 'README.md').write_text('hand edited')
            self.assertEqual(fleet.running_commit(root), sha + '-dirty')
            # A hand-copied tree has no git metadata, so the sha sloth-deploy recorded is
            # what the dashboard reports; with neither, the drift is simply unknown.
            plain = Path(tmp) / 'copied'
            plain.mkdir()
            (plain / '.sloth-commit').write_text('0123456789abcdef\n')
            self.assertEqual(fleet.running_commit(plain), '0123456789abcdef')
            (plain / '.sloth-commit').unlink()
            self.assertEqual(fleet.running_commit(plain), 'unknown')
        # Every dashboard page carries the running commit, so a stale deployment shows.
        self.assertIn('commit ' + fleet.running_commit(), fleet_service.commit_banner())

    def test_deploy_script_resolves_a_branch_through_origin(self):
        script = Path(__file__).resolve().parents[1] / 'deploy' / 'sloth-deploy'
        commit = ['git', '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-m']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            calls = root / 'systemctl.log'
            (bin_dir / 'systemctl').write_text('#!/usr/bin/env bash\n'
                                               f'echo "$@" >> {calls}\n')
            (bin_dir / 'systemctl').chmod(0o755)
            origin = root / 'origin'
            origin.mkdir()
            fleet.run(['git', 'init', '-b', 'main'], origin)
            (origin / 'README.md').write_text('first')
            fleet.run(['git', 'add', '.'], origin)
            fleet.run([*commit, 'First'], origin)
            first = fleet.run(['git', 'rev-parse', 'HEAD'], origin)
            fleet.run(['git', 'tag', 'v1'], origin)
            app = root / 'app'
            fleet.run(['git', 'clone', str(origin), str(app)], root)
            # The branch moves on origin after the clone, which is the whole point: a
            # fetch leaves the clone's own `main` where it was, so resolving the plain
            # name would redeploy the commit the clone was made from.
            (origin / 'README.md').write_text('second')
            fleet.run(['git', 'add', '.'], origin)
            fleet.run([*commit, 'Second'], origin)
            second = fleet.run(['git', 'rev-parse', 'HEAD'], origin)
            env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}',
                       SLOTH_APP_DIR=str(app))

            def deploy(ref):
                return subprocess.run([str(script), ref], env=env, capture_output=True, text=True)

            self.assertEqual(deploy('main').returncode, 0)
            self.assertEqual((app / '.sloth-commit').read_text().strip(), second)
            self.assertEqual(fleet.run(['git', 'rev-parse', 'HEAD'], app), second)
            self.assertIn('restart sloth-fleet', calls.read_text())
            # A tag or a sha has no origin/ prefix and resolves directly.
            self.assertEqual(deploy('v1').returncode, 0)
            self.assertEqual((app / '.sloth-commit').read_text().strip(), first)
            self.assertEqual(deploy(second).returncode, 0)
            self.assertEqual((app / '.sloth-commit').read_text().strip(), second)
            # A ref origin has never heard of deploys nothing at all.
            unknown = deploy('no-such-branch')
            self.assertNotEqual(unknown.returncode, 0)
            self.assertEqual((app / '.sloth-commit').read_text().strip(), second)
            # And a hand-copied directory is refused with the conversion to run first.
            plain = root / 'copied'
            plain.mkdir()
            refused = subprocess.run([str(script), 'main'], text=True, capture_output=True,
                                     env=dict(env, SLOTH_APP_DIR=str(plain)))
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('git clone', refused.stderr)

    def test_openspec_binary_is_configurable(self):
        from sloth import fleet_service
        binary = '/opt/openspec/bin/openspec'
        # The whole planning path shells out to OpenSpec, so a host that installed it
        # outside the coordinator's PATH, or that carries more than one version, can name
        # the binary through the environment.
        probe = subprocess.run([sys.executable, '-c', 'import sloth.fleet; print(sloth.fleet.OPENSPEC)'],
                               cwd=Path(__file__).resolve().parent.parent, text=True,
                               capture_output=True, env={**os.environ, 'SLOTH_OPENSPEC': binary})
        self.assertEqual(probe.stdout.strip(), binary)
        calls = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(fleet, 'OPENSPEC', binary):
            f = fleet.Fleet(tmp)
            repo = planned(f, [dict(title='Make a', floor=1, deps=[], read=[], edit=['a'],
                                    check=['true'])], calls)
            # Both call sites honour it: the plan commit validates the generated change,
            self.assertIn([binary, 'validate', 'initial-project', '--strict', '--no-interactive'],
                          calls)
            seen = []
            def service_run(args, cwd, **kw):
                seen.append(args)
                return json.dumps({'template': 'guide'})
            def codex_run(args, cwd, **kw):
                Path(args[args.index('-o') + 1]).write_text('{"question": "Which store?"}')
                return '', '', 0
            attempt = dict(f.claim('subscription'), id='plan', task=None)
            (repo / 'EXPLORATION.md').write_text('Options and tradeoffs')
            with patch.object(fleet_service, 'OPENSPEC', binary), \
                 patch.object(fleet_service, 'run', service_run), \
                 patch.object(fleet_service, 'provider_run', codex_run), \
                 patch.dict('os.environ', SLOTH_CHECK_IMAGE='test'):
                fleet_service.generate(f, 'subscription', {}, 'gpt-6.2-sol', attempt)
            # and the plan prompt collects the OpenSpec templates.
            self.assertTrue(seen)
            self.assertTrue(all(args[0] == binary for args in seen))
