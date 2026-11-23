"""Explicit external tools and local model settings."""
import json
import os
from pathlib import Path


def config_path():
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'sloth/config.json'


def load_config(path=None):
    path = Path(path) if path else config_path()
    data = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(data, dict) or set(data) - {'tools', 'profiles', 'runtime_paths'}:
        raise ValueError('Sloth config must contain only tools, profiles, and runtime_paths')
    tools = dict(aider='aider', openspec='openspec', git='git', opencode='opencode', bwrap='bwrap')
    supplied = data.get('tools', {})
    if (not isinstance(supplied, dict) or set(supplied) - tools.keys()
            or not all(isinstance(v, str) and v and '\x00' not in v for v in supplied.values())):
        raise ValueError('tools must map supported tool names to executable paths')
    tools.update(supplied)
    profiles = data.get('profiles', {})
    if not isinstance(profiles, dict):
        raise ValueError('profiles must be an object')
    paths = data.get('runtime_paths', [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in paths):
        raise ValueError('runtime_paths must contain absolute dependency paths')
    return {'tools': tools, 'profiles': profiles, 'runtime_paths': paths, 'config_file': str(path.resolve())}

