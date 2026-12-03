"""Loopback browser control and live model discovery for the hosted fleet."""
import base64
import fcntl
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.request
from urllib.parse import parse_qs

from .fleet import (ATTEMPT_CAP, Fleet, LANES, ALL_LANES, MANUAL_LANES, OPENSPEC, Superseded,
                    import_checklist, plan_prompt, run, running_commit)


def endpoint(cfg, route, body=None):
    headers = {'Content-Type': 'application/json'}
    if cfg.get('key_file'):
        headers['Authorization'] = 'Bearer ' + Path(cfg['key_file']).expanduser().read_text().strip()
    req = urllib.request.Request(cfg['url'] + route, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=900 if body else 4) as r:
        return json.loads(r.read(4 * 1024 * 1024))


def detect(lane, cfg, cwd):
    # The probes carry no prompt and read nothing, but no provider process gets the
    # filesystem root as its working directory either, so they run in the projects
    # directory the coordinator owns.
    if lane == 'subscription':
        run(['codex', 'login', 'status'], cwd, timeout=8)
        return 'codex'
    elif lane == 'kiro-cli':
        run([cfg['bin'], *cfg.get('probe', ['--version'])], cwd, timeout=8)
        return cfg['bin']
    elif cfg['model'] in [m['id'] for m in endpoint(cfg, '/models')['data']]:
        return cfg['model']


class ProviderError(Exception):
    # A failure of the provider rather than of the task: the lane is out of quota, logged
    # out, throttled or unreachable. `kind` is one of the four classes classify() returns
    # and decides both the lane's backoff window and whether the attempt is handed back.
    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


def provider_run(args, cwd, *, data=None, timeout=900):
    # Unlike fleet.run this never raises and returns the whole capture: the structured
    # event lines classify() reads are on stdout, which a raised ValueError would discard
    # in favour of a stderr tail.
    p = subprocess.run(args, cwd=cwd, input=data, capture_output=True, text=True, timeout=timeout)
    return p.stdout, p.stderr, p.returncode


QUOTA_TOKENS = ('usage_limit_reached', 'quota_exceeded', 'usage_not_included')
LIMIT_TOKENS = ('rate_limit_exceeded', 'retry_limit')
MONTHLY_TOKENS = ('MONTHLY_REQUEST_COUNT', 'DailyRequestCount')


def classify(stdout, stderr, returncode):
    # Both frontier providers report failures as structured events (codex `--json`,
    # kiro-cli `--output-format stream-json`), so only JSON-decodable lines are consulted
    # and the tokens are matched inside their keys and string fields. Prose is never
    # classified: a free-text line that happens to say "usage limit" means nothing here,
    # because the same words appear in ordinary model output. `connection_failed` and
    # every unrecognised code fall through to transient, which keeps the historic
    # two-minute cooldown as the default behaviour.
    if not returncode:
        return None
    def strings(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            value = [*value.keys(), *value.values()]
        return [s for v in value for s in strings(v)] if isinstance(value, list) else []
    found = []
    for line in (stdout + '\n' + stderr).splitlines():
        try:
            found.extend(strings(json.loads(line)))
        except ValueError:
            pass
    text = '\n'.join(found)
    throttling = 'ThrottlingError' in text
    if any(t in text for t in QUOTA_TOKENS) or (throttling and any(t in text for t in MONTHLY_TOKENS)):
        return 'quota_exhausted'
    if 'refresh_token_failed' in text:
        return 'auth_expired'
    if throttling or any(t in text for t in LIMIT_TOKENS):
        return 'rate_limited'
    return 'transient'


def generate(fleet, lane, cfg, provider, a):
    repo = fleet.repo(a['project'])
    # Generation runs in the attempt's own throwaway worktree, never in the live project
    # repository and never at the filesystem root: a frontier lane edits in place here
    # with trusted tools, so its working directory is the whole of its reach.
    wt = fleet.workspace(a)
    # Decision D1, the hybrid posture: only implementation work is agentic, and only on a
    # frontier lane. Planning stages stay JSON oracles on every lane because their output
    # is OpenSpec artifacts the harness validates and a schema-pinned dispatch manifest;
    # local lanes stay oracles because a 4096-token --chat-only endpoint at ~2.8 tok/s has
    # no tool loop to drive. Both halves get the same confinement and diff validation.
    agentic = lane in ('subscription', 'kiro-cli') and a['id'] not in ('explore', 'plan', 'dispatch')
    brief = (repo / 'BRIEF.md').read_text()
    checklist = import_checklist(repo)
    if a['id'] == 'dispatch':
        image = fleet.check_image(a['project'])
        names = run(['git', 'ls-files'], repo).splitlines()
        evidence = {}
        for name in names:
            path = repo / name
            if (not path.is_symlink() and path.is_file()
                    and (checklist.parent in path.parents or name.startswith(('tests/', 'harness/')))
                    and path.suffix in ('.md', '.py')):
                evidence[name] = path.read_text(errors='replace')[:4000]
        prompt = ('Prepare dispatch metadata for the EXISTING checklist. Return JSON with tasks '
                  'in dependency order, exactly once per unchecked original id, skipping checked IDs. '
                  'Each object has id, floor (1 laptop routine, 2 homelab intermediate, 3 frontier), '
                  'deps (earlier unchecked IDs only), edit and read (relative non-hidden text file '
                  'paths outside openspec), check (nonempty command argv that runs unchanged inside '
                  'the container image ' + image + ', with no network access and the project mounted '
                  'read-only, so use only commands and runtimes that image already provides and '
                  'never install anything), evidence (cite files indicating existing work or missing '
                  'verification). Use empty edit for verification-only work. Preserve scope and '
                  'parallelize independent tasks. Flag unmet runtime prerequisites honestly. '
                  'Use only the supplied snapshot, do not invoke tools. Answer concisely. Full checklist:\n' + checklist.read_text()
                  + '\nTracked files:\n' + '\n'.join(names) + '\nFile excerpts:\n' + json.dumps(evidence))
    elif a['id'] == 'explore':
        prompt = ('Explore this project brief before proposing implementation. Describe goals, '
                  'constraints, options, tradeoffs, assumptions and a recommended direction. '
                  'Return JSON with a Markdown string named exploration, or a single question '
                  'field if clarification is essential. Project brief:\n' + brief)
    elif a['id'] == 'plan':
        with tempfile.TemporaryDirectory() as tmp:
            run([OPENSPEC, 'new', 'change', 'initial-project'], tmp)
            templates = {}
            for kind in ('proposal', 'design', 'specs', 'tasks'):
                guide = json.loads(run([OPENSPEC, 'instructions', kind, '--change',
                                        'initial-project', '--json'], tmp))
                templates[kind] = guide['template']
        prompt = (plan_prompt(fleet.check_image(a['project']))
                  + ' If a material decision needs the owner, return {"question":"..."} instead.'
                  + '\nOpenSpec templates:\n' + json.dumps(templates) + '\nProject brief:\n' + brief
                  + '\nReviewed exploration:\n' + (repo / 'EXPLORATION.md').read_text())
    else:
        spec = (checklist or repo / 'openspec/changes/initial-project/specs/project/spec.md').read_text()
        if agentic:
            prompt = ('Implement the assigned task by editing files in place. Your working directory '
                      'is a disposable Git worktree of the project: the paths in the edit field are the '
                      'only ones you may create or modify, and every other path must be left exactly as '
                      'it is. Do not run any git command and do not use the network. The harness commits '
                      'the result, validates the diff against the declared edit scope and rejects the '
                      'attempt when anything outside it changed.\n'
                      + json.dumps(dict(brief=brief, task=a['task'], spec=spec)))
        else:
            files = {}
            for name in a['task']['read'] + a['task']['edit']:
                try:
                    files[name] = run(['git', 'show', a['base'] + ':' + name], repo, preserve=True)
                except ValueError:
                    if name in a['task']['read']:
                        raise
            prompt = ('Implement the assigned task. Return a JSON object with one field named files. '
                      'Inside files use the exact assigned edit paths as keys and complete file contents as strings.\n'
                      + json.dumps(dict(brief=brief, task=a['task'], files=files, spec=spec)))
    imported = repo / '.fleet-import.json'
    # The attempt worktree is itself a checkout of the imported project, so the inspection
    # instruction points at the model's own working directory instead of handing it the
    # live repository as a cwd.
    inspect_repo = imported.exists()
    if inspect_repo and a['id'] in ('explore', 'plan'):
        change = json.loads(imported.read_text())['change']
        prompt += (f'\nInspect the Git checkout in your working directory and openspec/changes/{change}/. '
                   'It is a disposable copy and you must not edit it. Account for existing '
                   'implementation, tests and completed work. Cite file paths.')
    if a.get('feedback'):
        prompt += '\nPrevious attempt failed verification:\n' + a['feedback']
    if lane == 'subscription':
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'answer'
            schema_args = []
            if a['id'] == 'dispatch':
                strings = {'type': 'array', 'items': {'type': 'string'}}
                properties = dict(id={'type': 'string'}, floor={'type': 'integer', 'enum': [1, 2, 3]},
                                  deps=strings, edit=strings, read=strings, check=strings,
                                  evidence={'type': 'string'})
                item = dict(type='object', properties=properties, required=list(properties),
                            additionalProperties=False)
                schema = Path(tmp) / 'dispatch-schema.json'
                schema.write_text(json.dumps(dict(type='object', required=['tasks'],
                    properties={'tasks': {'type': 'array', 'items': item}}, additionalProperties=False)))
                schema_args = ['--output-schema', str(schema)]
            # Decision D2. An agentic attempt has to write, and `workspace-write` grants
            # exactly its working directory - the throwaway worktree - keeping Codex's own
            # sandbox as a layer underneath the network-isolated acceptance check. The
            # approval policy is pinned because an approval prompt would block an
            # unattended run forever. Never `--yolo` or `-s danger-full-access`, which
            # would give that layer away for nothing; never `-a never`, which exits 2 on
            # `codex exec` 0.166.0. Oracle stages keep the read-only sandbox and the
            # final-message file they parse.
            sandbox = (['-s', 'workspace-write', '-c', 'approval_policy="never"'] if agentic
                       else ['-s', 'read-only', '-o', str(out)])
            stdout, stderr, code = provider_run(
                ['codex', 'exec', '--json', *schema_args, '--model', 'gpt-6.2-sol',
                 '-c', 'model_reasoning_effort="high"', '--ephemeral', '--skip-git-repo-check',
                 *sandbox, '-'],
                wt, data=prompt, timeout=900)
            if code:
                raise ProviderError(classify(stdout, stderr, code), (stderr or stdout).strip()[-500:])
            answer = '' if agentic else out.read_text()
    elif lane == 'kiro-cli':
        # STAGED, NOT ENABLED. This branch only runs when a task is manually routed to
        # kiro-cli, which the owner is deliberately not doing yet (no credit spend), and
        # the lane never auto-dispatches. The argv matches kiro-cli 2.37.0 (`chat
        # --trust-all-tools --no-interactive <prompt>` with the response on stdout); there
        # is no `exec` subcommand and no output-file flag. `--trust-all-tools` is what
        # makes the working directory the whole of the agent's reach, so the cwd is the
        # attempt worktree and nothing else. An implementation task is agentic and needs
        # no answer parsed back; a planning stage routed here still has to return JSON out
        # of the `--output-format stream-json` ACP event lines, and reading it out of the
        # final agent-message event is not written yet, so that half stays staged. See
        # docs/fleet.md and .agents/tasks/kiro-cli-detect-and-fleet-safe-tasks.md.
        stdout, stderr, code = provider_run([cfg['bin'], *cfg.get('args', []), prompt], wt,
                                            timeout=900)
        if code:
            raise ProviderError(classify(stdout, stderr, code), (stderr or stdout).strip()[-500:])
        answer = stdout
    else:
        body = dict(model=provider, messages=[dict(role='user', content=prompt + '\n/no_think')],
                    stream=False, chat_template_kwargs={'enable_thinking': False})
        if cfg.get('json_schema', lane == 'laptop'):
            paths = {path: {'type': 'string'} for path in a['task']['edit']}
            schema = {'type': 'object', 'required': ['files'], 'properties': {
                'files': {'type': 'object', 'properties': paths,
                          'minProperties': 1 if a['task']['edit'] else 0,
                          'additionalProperties': False}}, 'additionalProperties': False}
            body['response_format'] = {'type': 'json_schema', 'json_schema': {
                'name': 'edited_files', 'schema': schema}}
        result = endpoint(cfg, '/chat/completions', body)
        answer = result['choices'][0]['message']['content']
    if agentic:
        # The agent wrote its result into the worktree, so there is no payload to decode.
        # The sentinel tells finish() to validate and commit the diff that is already
        # there; an oracle attempt still has to return real JSON below.
        return {'edited': True}
    fields = {'dispatch': {'tasks'}, 'explore': {'exploration', 'question'}, 'plan': {'tasks', 'question'}}
    decoder = json.JSONDecoder()
    for i, ch in enumerate(answer):
        if ch == '{':
            try:
                result, _ = decoder.raw_decode(answer[i:])
                if isinstance(result, dict) and fields.get(a['id'], {'files'}).intersection(result):
                    return result
            except ValueError:
                pass
    raise ValueError('Model returned no usable JSON result')


class Cancelled(Exception):
    # Raised where the attempt lost its claim before it could report a result. Distinct
    # from a verification failure, which is the only thing allowed to consume an attempt.
    pass


# The generation runs in a child process whose only channels back are an exit status and a
# stderr tail, so the class the backoff ladder needs travels on a marker line rather than
# being re-derived from a traceback.
FAULT = 'sloth-provider-fault:'
# Per-lane backoff after a provider failure: first window and ceiling in seconds. A spent
# quota resets hours later, so retrying it in two minutes only burns the lane for days;
# expired auth needs a human, so it does not double; transient keeps the historic cooldown.
BACKOFF = {'quota_exhausted': (3600, 21600), 'auth_expired': (1800, 1800),
           'rate_limited': (60, 900), 'transient': (120, 120),
           'lease_expired': (120, 120)}
# How long one generation may run before the lease is revoked and the process group is
# killed. At the local lanes' ~2.8 tokens per second this is roughly 2600 tokens.
LEASE = 930
# Classes where the lane itself cannot work, so it reports offline for the whole window and
# eligible work falls through the capability ladder to a local lane instead of waiting.
HELD = ('quota_exhausted', 'auth_expired')
# Classes that say nothing about the task, so their reason is never fed to the next prompt
# as failed verification. A lease expiry is the lane running out of time rather than the
# work being wrong, so it still consumes an attempt - three of them quarantine the task
# with `lease_expired` on the row, which is a capacity problem for the owner to split -
# but it must not teach the model to chase a defect that is not there.
MUTED = HELD + ('lease_expired',)


def lane_penalty(fleet, lane, kind, note, now=None):
    now = time.monotonic() if now is None else now
    first, ceiling = BACKOFF[kind]
    previous = fleet.lane_state.get(lane) or {}
    strikes = previous['strikes'] + 1 if previous.get('kind') == kind else 1
    state = dict(kind=kind, note=note, strikes=strikes,
                 until=now + min(first * 2 ** (strikes - 1), ceiling))
    fleet.lane_state[lane] = state
    if kind in HELD:
        fleet.online[lane] = None
    return state


def lane_wait(fleet, lane, now=None):
    # Remaining backoff, 0 when the lane may work again. An expired entry is kept so the
    # next failure of the same kind doubles instead of restarting the ladder; a success
    # drops it.
    state = fleet.lane_state.get(lane)
    return max(0.0, state['until'] - (time.monotonic() if now is None else now)) if state else 0.0


def lane_badge(fleet, lane, now=None):
    # The owner needs to tell "nothing to do" from "parked until the quota window resets",
    # and a spent subscription from an expired login, since both look identical in a
    # provider's own login status.
    wait = lane_wait(fleet, lane, now)
    if not wait:
        return ''
    kind = fleet.lane_state[lane]['kind']
    label = kind.replace('_', ' ') + (' · needs login' if kind == 'auth_expired' else '')
    return label + ' · retry in ' + (f'{int(wait // 60)}m' if wait >= 60 else f'{int(wait)}s')


def commit_banner():
    # Deployment used to be a hand copy, which silently left the service running a months
    # old snapshot of the repository, so the running commit is on every page.
    return '<p>commit ' + html.escape(running_commit()) + '</p>'


def leased_generation(fleet, lane, cfg, provider, attempt):
    job = json.dumps([str(fleet.home), lane, cfg, provider, attempt])
    with subprocess.Popen([sys.executable, '-m', 'sloth.fleet_service', 'generate'],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as child:
        deadline = time.monotonic() + LEASE
        try:
            while time.monotonic() < deadline:
                with fleet.lock:
                    if fleet.active.get(lane) != attempt:
                        raise Cancelled('Attempt superseded')
                try:
                    out, err = child.communicate(job, timeout=1)
                    if child.returncode:
                        lines = err.strip()[-500:].splitlines()
                        faults = [l[len(FAULT):] for l in lines if l.startswith(FAULT)]
                        note = '\n'.join(l for l in lines if not l.startswith(FAULT)).strip()
                        if faults:
                            raise ProviderError(faults[-1], note)
                        raise ValueError(note)
                    return json.loads(out)
                except subprocess.TimeoutExpired:
                    job = None
            # The lane spent the whole lease without answering, which is a statement about
            # its throughput and not about the task, so it is classified rather than
            # reported as a verification failure.
            raise ProviderError('lease_expired', f'Generation lease timed out after {LEASE}s')
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)


def is_cancellation(fleet, lane, attempt, exc):
    # The owner withdrawing the lane, a revised plan and a lane takeover all kill the
    # attempt mid-flight, and the resulting exception says nothing about the task. Only a
    # task-attributable failure may teach the next prompt or consume one of three attempts.
    return bool(isinstance(exc, (Cancelled, Superseded))
                or fleet.active.get(lane) != attempt
                or fleet.controls.get(lane, 'enabled') != 'enabled'
                or not fleet.available(lane)
                or (fleet.home / 'control-requests' / lane).exists())


def attempt_worker(fleet, lane, cfg, provider, attempt):
    try:
        result = leased_generation(fleet, lane, cfg, provider, attempt)
        with fleet.lock:
            if fleet.active.get(lane) != attempt:
                raise Cancelled('Attempt superseded')
        fleet.finish(lane, attempt, result)
        with fleet.lock:
            fleet.lane_state.pop(lane, None)
    except Exception as exc:
        with fleet.lock:
            repo = fleet.repo(attempt['project'])
            note = str(exc)[-500:]
            kind = exc.kind if isinstance(exc, ProviderError) else None
            if is_cancellation(fleet, lane, attempt, exc):
                fleet.cancelled[lane] = note
                fleet.release_attempt(repo, attempt['id'], note)
            else:
                fleet.errors[lane] = note
                lane_penalty(fleet, lane, kind or 'transient', note)
                if kind in HELD:
                    # The provider is out of quota or logged out. Nothing about the task
                    # failed and the next prompt has nothing to learn, so the attempt goes
                    # back for another lane or for the next window.
                    fleet.release_attempt(repo, attempt['id'], note)
                else:
                    if kind not in MUTED:
                        fleet.feedback[attempt['project'], attempt['id']] = note
                    fleet.fail_attempt(repo, attempt['id'], kind or 'failed', note)
    finally:
        with fleet.lock:
            if fleet.active.get(lane) == attempt:
                fleet.active.pop(lane)


def quarantine_label(key, task, entry):
    return html.escape(f"{key} {task['title']} · quarantined · {entry.get('kind', 'failed')} · "
                       f"{entry.get('reason', '')} · attempt {entry.get('count', 0)}/{ATTEMPT_CAP}")


def sweep_label(name, note):
    # A project whose worktree metadata git cannot read is skipped rather than aborting
    # the sweep, which is only safe while the owner can see that it stopped being swept:
    # otherwise its .attempts worktrees accumulate forever on a host that never reboots.
    return '<p>' + html.escape(f'attempt sweep failed · {name} · {note}') + '</p>'


def monitor(fleet, cfg, lane):
    while True:
        try:
            with fleet.lock:
                fleet.apply_requests()
            provider = detect(lane, cfg, fleet.home)
            with fleet.lock:
                waiting = lane_wait(fleet, lane)
                if waiting and fleet.lane_state[lane]['kind'] in HELD:
                    # A login status and a model list cannot see a spent quota, so the
                    # lane only looks healthy: report it offline for the whole window.
                    provider = None
                if fleet.online.get(lane) != provider:
                    fleet.active.pop(lane, None)
                    if provider:
                        fleet.errors.pop(lane, None)
                fleet.online[lane] = provider
                if not waiting:
                    a = fleet.claim(lane)
                    if a:
                        fleet.errors.pop(lane, None)
                        fleet.cancelled.pop(lane, None)
                        threading.Thread(target=attempt_worker, daemon=True,
                                         args=(fleet, lane, cfg, provider, a)).start()
        except Exception as exc:
            with fleet.lock:
                fleet.online[lane] = None
                fleet.active.pop(lane, None)
                fleet.errors[lane] = str(exc)[:500]
        time.sleep(10)


def sweep_attempts(fleet):
    # The sweep is the only thing that reclaims a failed check's worktree, so it runs on a
    # timer as well as at startup; and no project repo may keep the service from starting,
    # so a sweep that still fails is recorded for the owner rather than raised.
    try:
        with fleet.lock:
            fleet.gc_attempts()
    except Exception as exc:
        fleet.gc_errors['sweep'] = str(exc)[-500:]


def gc_loop(fleet, interval):
    while True:
        time.sleep(interval)
        sweep_attempts(fleet)


def serve():
    home = Path(os.environ['SLOTH_FLEET_HOME']).expanduser()
    cfg = json.loads((home / 'config.json').read_text())
    lock = (home / 'service.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fleet = Fleet(home / 'projects')
    sweep_attempts(fleet)
    threading.Thread(target=gc_loop, daemon=True,
                     args=(fleet, cfg.get('gc_interval', 3600))).start()
    csrf = secrets.token_urlsafe(32)
    auth = 'Basic ' + base64.b64encode(('sloth:' + (home / 'password').read_text().strip()).encode()).decode()
    def options(values):
        return ''.join('<option>' + v + '</option>' for v in values)
    class Handler(BaseHTTPRequestHandler):
        def authorized(self):
            if hmac.compare_digest(self.headers.get('Authorization', '').encode(), auth.encode()):
                return True
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="Sloth"')
            self.end_headers()
        def do_GET(self):
            if not self.authorized():
                return
            form = '<form method="post"><input type="hidden" name="csrf" value="' + csrf + '">'
            with fleet.lock:
                rows = []
                for lane in ALL_LANES:
                    a = fleet.active.get(lane)
                    status = [fleet.online.get(lane) or 'unavailable', fleet.controls.get(lane, 'enabled')]
                    if not fleet.available(lane):
                        status.append('availability off')
                    badge = lane_badge(fleet, lane)
                    if badge:
                        status.append(badge)
                    if a:
                        status.append(a['project'] + '/' + a['id'])
                    if fleet.errors.get(lane):
                        status.append(fleet.errors[lane])
                    if fleet.cancelled.get(lane):
                        status.append('cancelled: ' + fleet.cancelled[lane])
                    rows.append('<p><b>' + lane + '</b> ' + html.escape(' · '.join(status)) + form
                                + '<input type="hidden" name="worker" value="' + lane + '"><select name="mode">'
                                + options(['enabled', 'drain', 'offline']) + '</select> <button>Set mode</button></form>')
                for name, note in sorted(fleet.gc_errors.items()):
                    rows.append(sweep_label(name, note))
                for repo in fleet.projects():
                    rows.append('<h3>' + repo.name + '</h3>')
                    question = repo / 'QUESTION.md'
                    if question.exists():
                        rows.append('<p>' + html.escape(question.read_text()) + form
                                    + f'<input type="hidden" name="project" value="{repo.name}">'
                                    + '<label>Answer <textarea name="answer" required></textarea></label>'
                                    + '<button>Resume planning</button></form>')
                        continue
                    pending = fleet.review(repo)
                    if pending:
                        stage, revision, docs = pending
                        rows.append('<h4>Review ' + stage + '</h4>')
                        for name, content in docs.items():
                            if stage == 'dispatch' and name == 'Dispatch details':
                                for t in json.loads(content):
                                    title = html.escape(t['id'] + ' ' + t['title'])
                                    rows.append('<details open><summary>' + title + '</summary><dl>')
                                    for label, value in [('Minimum worker', LANES[t['floor'] - 1]),
                                                         ('Depends on', ', '.join(t['deps']) or 'None'),
                                                         ('Edit', ', '.join(t['edit']) or 'Verification only'),
                                                         ('Read', ', '.join(t['read']) or 'None'),
                                                         ('Check (argv)', json.dumps(t['check'])),
                                                         ('Evidence', t['evidence'])]:
                                        rows.append('<dt>' + label + '</dt><dd>' + html.escape(value) + '</dd>')
                                    rows.append('</dl></details>')
                                continue
                            rows.append('<details open><summary>' + html.escape(name) + '</summary><pre>'
                                        + html.escape(content) + '</pre></details>')
                        label = ('Generate proposal' if stage == 'exploration'
                                 else 'Approve dispatch' if stage == 'dispatch' else 'Approve proposal and start queue')
                        rows.append(form + f'<input type="hidden" name="project" value="{repo.name}">'
                                    + f'<input type="hidden" name="review" value="{stage}">'
                                    + f'<input type="hidden" name="revision" value="{revision}">'
                                    + '<button>' + label + '</button></form>')
                        continue
                    tasks = fleet.tasks(repo)
                    if not tasks:
                        rows.append('<p>Completed</p>')
                    ledger = fleet.attempt_state(repo)
                    for key, t in tasks.items():
                        entry = ledger.get(key, {})
                        if entry.get('quarantined'):
                            rows.append('<p>' + quarantine_label(key, t, entry) + form
                                        + f'<input type="hidden" name="project" value="{repo.name}">'
                                        + f'<input type="hidden" name="task" value="{key}">'
                                        + '<button name="release" value="1">Release</button></form>')
                            continue
                        rows.append('<p>' + html.escape(f"{key} {t['title']} · floor {t['floor']} · "
                                    + (fleet.assignments(repo).get(key) or 'automatic')) + form
                                    + f'<input type="hidden" name="project" value="{repo.name}">'
                                    + f'<input type="hidden" name="task" value="{key}"><select name="lane">'
                                    + options(['automatic', *LANES[t['floor']-1:], *MANUAL_LANES]) + '</select> <button>Assign</button></form>')
                choices = fleet.import_choices()
                if choices:
                    rows.append('<h2>Import existing project</h2>' + form
                                + '<label>Repository / OpenSpec change <select name="import">'
                                + options(choices) + '</select></label> <button>Import for review</button></form>')
            page = ('<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width">'
                    '<title>Sloth fleet</title><style>body{max-width:52rem;margin:2rem auto;padding:1rem;'
                    'font:1rem system-ui}pre{white-space:pre-wrap;overflow-wrap:anywhere}input,textarea,select,button{font:inherit}textarea{display:block;width:95%}</style>'
                    '<h1>Sloth fleet</h1>' + commit_banner() + ''.join(rows) + '<h2>New project</h2>' + form
                    + '<label>Project slug <input name="project" required></label><label>Brief'
                    '<textarea name="brief" required></textarea></label><button>Queue project</button></form>')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            self.wfile.write(page.encode())
        def do_POST(self):
            if not self.authorized():
                return
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 65536:
                    raise ValueError('Invalid form size')
                p = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
                if not hmac.compare_digest(p['csrf'], csrf):
                    raise ValueError('Reload the dashboard')
                with fleet.lock:
                    if 'mode' in p:
                        fleet.control(p['worker'], p['mode'])
                    elif 'import' in p:
                        fleet.import_project(p['import'])
                    elif 'review' in p:
                        fleet.approve(fleet.repo(p['project']), p['review'], p['revision'])
                    elif 'answer' in p:
                        repo = fleet.repo(p['project'])
                        q = repo / 'QUESTION.md'
                        with (repo / 'BRIEF.md').open('a') as brief:
                            brief.write('\n\n' + q.read_text() + '\n' + p['answer'])
                        q.unlink()
                        fleet.commit(repo, 'Record project clarification')
                    elif 'release' in p:
                        fleet.release_quarantine(fleet.repo(p['project']), p['task'])
                    elif 'task' in p:
                        fleet.assign(p['project'], p['task'], '' if p['lane'] == 'automatic' else p['lane'])
                    else:
                        fleet.create(p['project'], p['brief'])
            except (ValueError, KeyError, OSError) as exc:
                return self.send_error(400, explain=str(exc))
            self.send_response(303)
            self.send_header('Location', '/')
            self.end_headers()
    server = ThreadingHTTPServer(('127.0.0.1', 8879), Handler)
    if 'dashboard_tunnel' in cfg:
        tunnel = cfg['dashboard_tunnel']
        peers = frozenset(tunnel['connector_ips'])

        class ConnectorServer(ThreadingHTTPServer):
            def verify_request(self, request, client_address):
                return client_address[0] in peers

        external = ConnectorServer((tunnel['listen_ip'], 8879), Handler)
        threading.Thread(target=external.serve_forever, daemon=True).start()
    for lane in ALL_LANES:
        threading.Thread(target=monitor, args=(fleet, cfg.get(lane, {}), lane), daemon=True).start()
    server.serve_forever()


if __name__ == '__main__':
    if sys.argv[1:] == ['generate']:
        home, lane, cfg, provider, attempt = json.load(sys.stdin)
        try:
            print(json.dumps(generate(Fleet(home), lane, cfg, provider, attempt)))
        except ProviderError as exc:
            print(exc, file=sys.stderr)
            sys.exit(FAULT + exc.kind)
    elif sys.argv[1:2] == ['control']:
        # Queue an out-of-process lane control request for the running coordinator
        # (used by deploy/sloth-laptop-available to flip the laptop lane offline/enabled
        # alongside the availability flag). The service applies it on its next tick.
        # With --wait <seconds> this blocks until the coordinator consumed the request
        # and controls.json reports the mode, so the caller can order a GPU shutdown
        # after the in-flight attempt was actually cancelled; a timeout exits non-zero.
        args = sys.argv[2:]
        wait = 0.0
        if '--wait' in args:
            index = args.index('--wait')
            wait = float(args[index + 1])
            del args[index:index + 2]
        lane, mode = args
        home = Path(os.environ['SLOTH_FLEET_HOME']).expanduser()
        fleet = Fleet(home / 'projects')
        fleet.request_control(lane, mode)
        deadline = time.monotonic() + wait
        while wait:
            applied = json.loads(fleet.settings.read_text()) if fleet.settings.exists() else {}
            if not (fleet.home / 'control-requests' / lane).exists() and applied.get(lane) == mode:
                break
            if time.monotonic() >= deadline:
                sys.exit(f'Coordinator did not apply {lane} {mode} within {wait}s')
            time.sleep(0.5)
    else:
        serve()
