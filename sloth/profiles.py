"""Local inference identity, budgets, and environment preflight."""
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Inference endpoint redirects are not allowed')


def request(profile, route, body=None, timeout=10):
    origin = profile['endpoint'].removesuffix('/v1')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    payload = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(origin + route, data=payload, headers={'Content-Type': 'application/json'})
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('Inference response exceeded 8 MiB')
        return json.loads(raw)


def profile(config, name):
    value = config['profiles'].get(name)
    required = {'endpoint', 'model', 'context', 'output', 'edit_format', 'timeout'}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - {'thinking'}:
        raise ValueError(f'Profile {name!r} requires endpoint/model/context/output/edit_format/timeout')
    value = dict(value)
    endpoint = urllib.parse.urlsplit(value['endpoint']) if isinstance(value['endpoint'], str) else None
    try:
        local = endpoint and ipaddress.ip_address(endpoint.hostname).is_loopback
        valid = (local and endpoint.scheme == 'http' and endpoint.path.rstrip('/') == '/v1'
                 and endpoint.port and not endpoint.username and not endpoint.password
                 and not endpoint.query and not endpoint.fragment)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError('Use an explicit loopback HTTP endpoint such as http://127.0.0.1:8765/v1')
    value['endpoint'] = value['endpoint'].rstrip('/')
    if not isinstance(value['model'], str) or not value['model'].strip() or '\x00' in value['model']:
        raise ValueError('Profile model must be the exact served model ID')
    if not all(type(value[k]) is int and value[k] > 0 for k in ('context', 'output')):
        raise ValueError('Context and output must be positive integer token budgets')
    if value['output'] >= value['context']:
        raise ValueError('Reserve context capacity beyond the output budget')
    if value['edit_format'] != 'diff':
        raise ValueError('Only qualified Aider diff edits are supported initially')
    if (type(value['timeout']) not in (int, float) or not math.isfinite(value['timeout'])
            or value['timeout'] <= 0 or value['timeout'] > 86400):
        raise ValueError('Attempt timeout must be positive and at most one day')
    if 'thinking' in value and type(value['thinking']) is not bool:
        raise ValueError('thinking must be boolean; arbitrary reasoning controls are unsupported')
    return value


def state_home():
    return Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'sloth'


def identity(value, tools):
    versions = {}
    for name in ('aider', 'openspec', 'git', 'bwrap'):
        executable = shutil.which(tools[name])
        if not executable:
            raise ValueError(f'Missing executable: {name} ({tools[name]})')
        completed = subprocess.run([executable, '--version'], text=True, capture_output=True, timeout=30)
        if completed.returncode:
            raise ValueError(f'Cannot identify installed {name} version')
        versions[name] = {'executable': str(Path(executable).resolve()), 'version': completed.stdout.strip()}
    return {'profile': value, 'tools': versions}


def qualification_path(facts):
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    return state_home() / 'qualifications' / (digest + '.json')


def preflight(value, config, storage, require_qualification=True):
    facts = identity(value, config['tools'])
    for name in ('timeout', 'systemd-socket-activate'):
        if not shutil.which(name):
            raise ValueError(f'Missing Linux prerequisite: {name}')
    if not Path('/usr/lib/systemd/systemd-socket-proxyd').is_file():
        raise ValueError('Missing systemd-socket-proxyd')
    storage = Path(storage)
    storage.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryFile(dir=storage) as probe:
        probe.write(b'sloth')
        probe.flush()
    if shutil.disk_usage(storage).free < 16 * 1024 * 1024:
        raise ValueError('Run storage needs at least 16 MiB free; project/build size may require more')
    # This probe runs trusted /usr/bin/true only, with the same namespace/overlay requirements.
    with tempfile.TemporaryDirectory(dir=storage) as temporary:
        result = subprocess.run([config['tools']['bwrap'], '--unshare-all', '--die-with-parent',
                                 '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
                                 '--symlink', 'usr/lib', '/lib64', '--overlay-src', temporary,
                                 '--tmp-overlay', '/project', '--', '/usr/bin/true'],
                                text=True, capture_output=True, timeout=10)
        if result.returncode:
            raise ValueError(f'Isolation preflight failed: {result.stderr[-1000:]}')
    last_error = None
    for _ in range(3):
        try:
            models = request(value, '/v1/models')
            if [m.get('id') for m in models.get('data', [])] != [value['model']]:
                raise ValueError('Loaded model differs from profile; expected exactly ' + value['model'])
            last_error = None
            break
        except (OSError, urllib.error.URLError) as exc:
            last_error = exc
    if last_error:
        raise ValueError(f'Endpoint unavailable after three preflight checks: {last_error}')
    try:
        props = request(value, '/props')
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        props = {}
    served = props.get('default_generation_settings', {}).get('n_ctx')
    if type(served) is int and value['context'] > served:
        raise ValueError(f'Configured context {value["context"]} exceeds served context {served}')
    facts['served_context'] = served
    facts['engine'] = {k: props[k] for k in ('build_info', 'model_path') if k in props}
    path = qualification_path(facts)
    if require_qualification:
        if not path.is_file():
            raise ValueError('Profile is not qualified; run sloth qualify PROFILE first')
        result = json.loads(path.read_text())
        if result.get('identity') != facts or result.get('passed') is not True:
            raise ValueError('Qualification no longer matches this profile and installed tools')
    return facts
