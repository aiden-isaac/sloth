"""Small atomic requests from observers to the sole run writer."""
import json
from pathlib import Path
import tempfile
import uuid

from .state import save


def submit(directory, action):
    if action not in ('pause', 'stop'):
        raise ValueError('Run control must be pause or stop')
    directory = Path(directory)
    existing = directory / 'control.json'
    if action == 'pause' and existing.exists() and (directory / 'state.json').exists():
        previous = json.loads(existing.read_text())
        state = json.loads((directory / 'state.json').read_text())
        if previous.get('action') == 'stop' and previous.get('id') != state.get('control_seen'):
            return
    request = {'id': uuid.uuid4().hex, 'action': action}
    with tempfile.NamedTemporaryFile('w', dir=directory, prefix='.control-', delete=False) as stream:
        path = Path(stream.name)
        json.dump(request, stream)
    path.replace(directory / 'control.json')


def poll(state):
    path = Path(state['directory']) / 'control.json'
    if path.exists():
        request = json.loads(path.read_text())
        if request.get('id') != state.get('control_seen'):
            if request.get('action') not in ('pause', 'stop'):
                raise ValueError('Invalid run control request')
            state['control_seen'] = request['id']
            state[request['action'] + '_requested'] = True
            save(state['directory'], state)
    return state.get('stop_requested', False)
