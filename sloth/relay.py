"""A single-attempt, bounded text-chat bridge to the selected local model."""
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socketserver
import threading
import time
import urllib.error

from .profiles import request


def count_tokens(profile, body):
    try:
        result = request(profile, '/v1/chat/completions/input_tokens', body)
        count = result.get('input_tokens')
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # Template + loaded-model tokenizer is a verified fallback, never a character estimate.
        prompt = request(profile, '/apply-template', body).get('prompt')
        if not isinstance(prompt, str):
            raise ValueError('Backend cannot render the actual chat template')
        tokens = request(profile, '/tokenize', {'content': prompt, 'add_special': True,
                                               'parse_special': True}).get('tokens')
        count = len(tokens) if isinstance(tokens, list) else None
    if type(count) is not int or count < 0:
        raise ValueError('Backend did not supply a valid loaded-model token count')
    return count


class Relay(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, profile, evidence=None):
        self.profile = profile
        self.evidence = evidence if evidence is not None else []
        self.generations = 0
        self.guard = threading.Lock()
        self.thread = None
        super().__init__(str(path), Handler)

    def __enter__(self):
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=2)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, value):
        raw = json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path != '/v1/models':
            return self.reply(404, {'error': {'message': 'Relay route is not allowed'}})
        try:
            data = request(self.server.profile, '/v1/models')
            if [m.get('id') for m in data.get('data', [])] != [self.server.profile['model']]:
                raise ValueError('Loaded model identity changed')
            self.reply(200, data)
        except (ValueError, OSError) as exc:
            self.reply(502, {'error': {'message': str(exc)}})

    def do_POST(self):
        started = time.monotonic()
        record = {'outcome': 'rejected', 'usage': None, 'finish_reason': None}
        try:
            if self.path != '/v1/chat/completions':
                raise ValueError('Relay route is not allowed')
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2 * 1024 * 1024:
                raise ValueError('Request body must be between 1 byte and 2 MiB')
            self.connection.settimeout(10)
            body = json.loads(self.rfile.read(length))
            profile = self.server.profile
            if not isinstance(body, dict) or body.get('model') != profile['model']:
                raise ValueError('Request model does not match the selected profile')
            if body.get('stream') or body.get('tools') or body.get('functions') or body.get('n', 1) != 1:
                raise ValueError('Only one nonstreaming text-chat completion is permitted')
            messages = body.get('messages')
            if (not isinstance(messages, list) or not messages
                    or not all(isinstance(m, dict) and m.get('role') in ('system', 'user', 'assistant')
                               and isinstance(m.get('content'), str) for m in messages)):
                raise ValueError('Only text chat messages are supported')
            cap = body.pop('max_completion_tokens', body.get('max_tokens', profile['output']))
            if type(cap) is not int or not 0 < cap <= profile['output']:
                raise ValueError('Request output exceeds the selected profile budget')
            body['max_tokens'] = cap
            if 'thinking' in profile:
                body['chat_template_kwargs'] = {'enable_thinking': profile['thinking']}
            models = request(profile, '/v1/models')
            if [m.get('id') for m in models.get('data', [])] != [profile['model']]:
                raise ValueError('Loaded model identity changed')
            tokens = count_tokens(profile, body)
            record['input_tokens'] = tokens
            if tokens + cap > profile['context']:
                raise ValueError(f'Actual prompt {tokens} + output {cap} exceeds context {profile["context"]}')
            with self.server.guard:
                if self.server.generations:
                    raise ValueError('One generation per attempt; nested or automatic retries are disabled')
                self.server.generations += 1
            record['outcome'] = 'in_flight'
            result = request(profile, '/v1/chat/completions', body, timeout=profile['timeout'])
            choices = result.get('choices', [])
            if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
                raise ValueError('Backend returned an invalid chat completion')
            record.update(outcome='completed', usage=result.get('usage'),
                          finish_reason=choices[0].get('finish_reason'), timings=result.get('timings'))
            self.reply(200, result)
        except (ValueError, OSError) as exc:
            record['error'] = str(exc)
            if record['outcome'] == 'in_flight':
                record['outcome'] = 'ambiguous_endpoint_failure'
            self.reply(400 if record['outcome'] == 'rejected' else 502,
                       {'error': {'message': str(exc), 'type': 'sloth_request_refused'}})
        finally:
            record['seconds'] = round(time.monotonic() - started, 3)
            self.server.evidence.append(record)
