import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from unittest import TestCase

from board.http import JsonHandler, LOOPBACK, serve_board
from release.http import serve_release

P1 = [0, 0]
P2 = [0, 1]
P3 = [0, 2]
FULL_VIEW = {'top': 0, 'left': 0, 'rows': 8, 'columns': 8}
SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'night.json'


def sample_input():
    return json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))


def http_request(port, method, path, body=None):
    connection = HTTPConnection(LOOPBACK, port, timeout=25)
    try:
        if body is None:
            connection.request(method, path)
        else:
            connection.request(method, path, json.dumps(body), {'Content-Type': 'application/json'})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


class DeliveryGate:
    def __init__(self, stage, drop):
        self.stage = stage
        self.drop = drop
        self.arrived = Event()
        self.proceed = Event()
        self.claimed = False
        self.command = None
        self.receipt = None

    def wait(self):
        if not self.arrived.wait(8):
            raise AssertionError(f'delivery did not reach relay boundary {self.stage}')


class RelayHandler(JsonHandler):
    def do_GET(self):
        self.respond(self._forward_get)

    def do_POST(self):
        self.respond(self._forward_post, post=True)

    def _forward_get(self, path):
        return http_request(self.server.board_port, 'GET', path)

    def _gate(self, stage, command, response=None):
        with self.server.gate_lock:
            gate = self.server.gates.get(command['request_id'])
            if gate is None or gate.stage != stage or gate.claimed:
                return None
            gate.claimed = True
            gate.command = command
            gate.receipt = response[1] if response is not None else None
        gate.arrived.set()
        if not gate.proceed.wait(12):
            return 'timeout'
        return 'drop' if gate.drop else None

    def _forward_post(self, path, body):
        if path != '/internal/activate':
            return http_request(self.server.board_port, 'POST', path, body)
        before = self._gate('before', body)
        if before == 'drop':
            return None
        if before == 'timeout':
            return 504, {'error': 'relay_gate_timeout'}
        result = http_request(self.server.board_port, 'POST', path, body)
        if result[0] == 200:
            after = self._gate('after', body, result)
            if after == 'drop':
                return None
            if after == 'timeout':
                return 504, {'error': 'relay_gate_timeout'}
        return result


def _run_server(stack, server):
    stack.callback(server.server_close)
    thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        thread.join()

    stack.callback(stop)
    return server.server_port


class Theatre:
    def __enter__(self):
        with ExitStack() as resources:
            self.root = Path(resources.enter_context(TemporaryDirectory(prefix='tactile-star-charts-')))
            self.pool = resources.enter_context(ThreadPoolExecutor(max_workers=4))
            self.gates = {}
            self.gate_lock = Lock()
            self.servers = ExitStack()
            resources.callback(self.servers.close)
            self._start_servers()
            self.resources = resources.pop_all()
        return self

    def __exit__(self, *error):
        with self.gate_lock:
            for gate in self.gates.values():
                gate.proceed.set()
        return self.resources.__exit__(*error)

    def _start_servers(self):
        with ExitStack() as starting:
            board_port = _run_server(starting, serve_board(self.root / 'board.db'))
            relay = ThreadingHTTPServer((LOOPBACK, 0), RelayHandler)
            relay.board_port = board_port
            relay.gates = self.gates
            relay.gate_lock = self.gate_lock
            relay_port = _run_server(starting, relay)
            self.port = _run_server(starting, serve_release(self.root / 'release.db', relay_port))
            self.servers.enter_context(starting.pop_all())

    def restart(self):
        self.servers.close()
        self._start_servers()

    @contextmanager
    def boundary(self, request_id, stage, *, drop=False):
        gate = DeliveryGate(stage, drop)
        with self.gate_lock:
            if request_id in self.gates:
                raise ValueError('a relay gate is already registered for this change')
            self.gates[request_id] = gate
        try:
            yield gate
        finally:
            gate.proceed.set()
            with self.gate_lock:
                del self.gates[request_id]

    def request(self, path, body=None):
        return http_request(self.port, 'GET' if body is None else 'POST', path, body)

    def submit(self, path, body):
        return self.pool.submit(self.request, path, body)

    def ok(self, path, body=None):
        status, result = self.request(path, body)
        if status != 200:
            raise AssertionError(f'{path} returned {status}: {result}')
        return result

    def draft(self, draft_id, points, *, version='night:1', viewport=None):
        return self.ok('/drafts', {
            'draft_id': draft_id, 'observation_version': version,
            'point_ids': points, 'viewport': FULL_VIEW if viewport is None else viewport,
        })

    def approve(self, draft_id, approval_id):
        return self.ok('/approvals', {'draft_id': draft_id, 'request_id': approval_id})

    def prepare(self, draft_id, points, approval_id):
        self.draft(draft_id, points)
        return self.approve(draft_id, approval_id)

    def open(self, session_id='lecture', station_id='desk', *, rows=4, columns=4):
        return self.ok('/sessions', {
            'session_id': session_id, 'station_id': station_id, 'rows': rows, 'columns': columns,
        })

    def mark(self, marker_id, pins, station_id='desk'):
        return self.ok('/markers', {'station_id': station_id, 'marker_id': marker_id, 'pins': pins})

    def close(self, handover_id='shift', session_id='lecture'):
        return self.ok('/sessions/close', {'session_id': session_id, 'handover_id': handover_id})


def order(request_id, approval_id, station_id='desk'):
    return {'request_id': request_id, 'approval_id': approval_id, 'station_id': station_id}


def emit_scenario(case_id, *, input_record, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    if actual != expected or downstream_actual != downstream_expected:
        raise AssertionError(f'scenario {case_id} did not match its independent expectations')
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id,
        'input': input_record,
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': code_paths,
        'oracle': oracle,
    }, ensure_ascii=False, sort_keys=True), flush=True)


class TheatreTest(TestCase):
    def setUp(self):
        self.site = self.enterContext(Theatre())
        self.sample = sample_input()
        self.site.ok('/observations', self.sample)

    def expect_status(self, status, path, body=None):
        actual, response = self.site.request(path, body)
        self.assertEqual(actual, status, response)
        return response
