"""Measured outcomes without inventing absent backend telemetry."""
import json
import math
from pathlib import Path


def measured_sum(rows, key):
    values = [row[key] for row in rows if type(row.get(key)) in (int, float)
              and math.isfinite(row[key]) and row[key] >= 0]
    return round(sum(values), 3) if values else None


def metrics(state):
    directory = Path(state['directory'])
    results = []
    requests = []
    for path in directory.glob('*.result.json'):
        results.append((path.name, json.loads(path.read_text())))
    for task in state['attempts']:
        for path in (directory / task).glob('*.result.json'):
            results.append((path.name, json.loads(path.read_text())))
        for path in (directory / task).glob('*.request.json'):
            requests.extend(json.loads(path.read_text()))
    responses = [record for record in requests if record.get('outcome') == 'completed']
    usage = [record['usage'] for record in responses if isinstance(record.get('usage'), dict)]
    return {'verified_tasks': len(state['completed']), 'editor_attempts': sum(state['attempts'].values()),
            'editor_seconds': measured_sum([r for name, r in results if name.endswith('.aider.result.json')], 'seconds'),
            'verification_seconds': measured_sum([r for name, r in results if not name.endswith('.aider.result.json')], 'seconds'),
            'request_seconds': measured_sum(responses, 'seconds'), 'measured_responses': len(responses),
            'responses_with_usage': len(usage), 'prompt_tokens_reported': measured_sum(usage, 'prompt_tokens'),
            'completion_tokens_reported': measured_sum(usage, 'completion_tokens'),
            'prefill_seconds': None, 'decode_seconds': None,
            'backend_timings': [r['timings'] for r in responses if isinstance(r.get('timings'), dict)],
            'scope': 'Verified fixture/task outcomes and measured durations; no general model-quality claim'}
