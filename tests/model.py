from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value):
        data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == '/props':
            return self.reply({'default_generation_settings': {'n_ctx': 16384}})
        return self.reply({'data': [{'id': 'test-model'}]})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/input_tokens'):
            return self.reply({'input_tokens': 200})
        self.server.messages.append(data)
        index = len(self.server.messages) - 1
        gate = getattr(self.server, 'gate', None)
        if gate is not None and index == 0:
            self.server.started.set()
            gate.wait(timeout=40)
        filename, old, new = self.server.patches[min(index, len(self.server.patches) - 1)]
        self.reply({'id': 'fixture', 'object': 'chat.completion', 'created': 1, 'model': 'test-model',
                    'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant',
                    'content': f'{filename}\n```text\n<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE\n```'}}],
                    'usage': {'prompt_tokens': 200, 'completion_tokens': 30, 'total_tokens': 230}})


def server(patches=None):
    result = ThreadingHTTPServer(('127.0.0.1', 0), ModelHandler)
    result.messages = []
    result.patches = patches or [('answer.txt', 'old', 'first'), ('answer.txt', 'first', 'done')]
    return result
