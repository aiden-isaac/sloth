import copy
import http.client
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from sloth.relay import Relay, count_tokens
from test_profiles import VALUE


class RelayTest(unittest.TestCase):
    def call(self, body, token_count=20, route='/v1/chat/completions'):
        forwarded = []
        def upstream(profile, path, value=None, timeout=10):
            if path == '/v1/models':
                return {'data': [{'id': profile['model']}]}
            if path.endswith('/input_tokens'):
                return {'input_tokens': token_count}
            forwarded.append(copy.deepcopy(value))
            return {'choices': [{'message': {'content': 'done'}, 'finish_reason': 'stop'}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'model.sock'
            with patch('sloth.relay.request', side_effect=upstream), Relay(path, VALUE) as relay:
                connection = http.client.HTTPConnection('localhost')
                connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                connection.sock.connect(str(path))
                connection.request('POST', route, json.dumps(body), {'Content-Type': 'application/json'})
                response = connection.getresponse()
                status, data = response.status, json.loads(response.read())
                connection.close()
                return status, data, forwarded, relay.evidence

    def test_real_http_budget_gate_and_missing_telemetry(self):
        body = {'model': 'test-model', 'messages': [{'role': 'user', 'content': 'edit'}]}
        status, _, forwarded, evidence = self.call(body)
        self.assertEqual(status, 200)
        self.assertEqual(forwarded[0]['max_tokens'], VALUE['output'])
        self.assertIsNone(evidence[0]['usage'])
        status, _, forwarded, _ = self.call(body, token_count=16384)
        self.assertEqual(status, 400)
        self.assertFalse(forwarded)

    def test_refuses_unsafe_requests_before_generation(self):
        body = {'model': 'test-model', 'messages': [{'role': 'user', 'content': 'edit'}]}
        for changes in ({'model': 'another'}, {'stream': True}, {'messages': []},
                        {'max_tokens': 99999}, {'tools': [{'name': 'shell'}]}):
            with self.subTest(changes=changes):
                status, _, forwarded, _ = self.call(dict(body, **changes))
                self.assertEqual(status, 400)
                self.assertFalse(forwarded)
        self.assertEqual(self.call(body, route='/v1/arbitrary')[0], 400)

    def test_tokenizer_fallback_and_unknown_counts(self):
        missing = urllib.error.HTTPError('local', 404, 'missing', {}, None)
        with patch('sloth.relay.request', side_effect=[missing, {'prompt': 'rendered'}, {'tokens': [1, 2]}]):
            self.assertEqual(count_tokens(VALUE, {}), 2)
        with patch('sloth.relay.request', return_value={}):
            with self.assertRaisesRegex(ValueError, 'valid.*token count'):
                count_tokens(VALUE, {})
