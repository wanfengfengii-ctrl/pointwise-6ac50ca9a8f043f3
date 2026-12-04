"""Loopback fixture for exercising the two services independently."""
import json
from contextlib import ExitStack, contextmanager
from http.client import HTTPException, RemoteDisconnected
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from board.http import JsonHandler, LOOPBACK, serve_board
from release.http import serve_release
from tests.support import DeliveryGate, FULL_VIEW, P1, P2, P3, _run_server, http_request, order, sample_input


class RelayHandler(JsonHandler):
    def do_GET(self):
        self.respond(lambda path: self.forward("GET", path))

    def do_POST(self):
        self.respond(lambda path, body: self.forward("POST", path, body), post=True)

    def gate(self, method, path, stage, body, response=None):
        with self.server.gate_lock:
            gate = self.server.gates.get((method, path, stage))
            if gate is None or gate.claimed:
                return None
            gate.claimed = True
            gate.command = body
            gate.receipt = response[1] if response is not None else None
        gate.arrived.set()
        if not gate.proceed.wait(12):
            return "timeout"
        return "drop" if gate.drop else None

    def forward(self, method, path, body=None):
        if self.server.cut.is_set():
            return None
        action = self.gate(method, path, "before", body)
        if action == "drop":
            return None
        if action == "timeout":
            return 504, {"error": "relay_gate_timeout"}
        try:
            response = http_request(self.server.target_port, method, path, body)
        except (OSError, HTTPException):
            return 503, {"error": "relay_target_unavailable"}
        if response[0] == 200:
            action = self.gate(method, path, "after", body, response)
            if action == "drop":
                return None
            if action == "timeout":
                return 504, {"error": "relay_gate_timeout"}
        return response


def start_relay(stack, target_port):
    server = ThreadingHTTPServer((LOOPBACK, 0), RelayHandler)
    server.target_port = target_port
    server.cut = Event()
    server.gates = {}
    server.gate_lock = Lock()
    _run_server(stack, server)
    return server


@contextmanager
def pause(relay, method, path, stage, *, drop=False):
    if stage not in {"before", "after"}:
        raise ValueError("stage must be before or after")
    key = (method, path, stage)
    gate = DeliveryGate(stage, drop)
    with relay.gate_lock:
        if key in relay.gates:
            raise ValueError("a gate already exists for this endpoint and stage")
        relay.gates[key] = gate
    try:
        yield gate
    finally:
        gate.proceed.set()
        with relay.gate_lock:
            del relay.gates[key]


class GuideSite:
    def __enter__(self):
        with ExitStack() as resources:
            self.root = Path(resources.enter_context(TemporaryDirectory(prefix="star-guide-")))
            self.servers = resources.enter_context(ExitStack())
            self._start()
            self.resources = resources.pop_all()
        return self

    def __exit__(self, *exc):
        return self.resources.__exit__(*exc)

    def _start(self):
        with ExitStack() as running:
            self.board_port = _run_server(running, serve_board(self.root / "board.db"))
            self.peer = start_relay(running, self.board_port)
            release_port = _run_server(running, serve_release(self.root / "release.db", self.peer.server_port))
            self.desk = start_relay(running, release_port)
            self.servers.enter_context(running.pop_all())

    def restart(self):
        self.servers.close()
        self._start()

    def release(self, method, path, body=None):
        return http_request(self.desk.server_port, method, path, body)

    def board(self, method, path, body=None):
        return http_request(self.board_port, method, path, body)


def ok(request, method, path, body=None):
    status, record = request(method, path, body)
    if status != 200:
        raise AssertionError(f"{method} {path} returned {status}: {record}")
    return record


def prepare_sample(site):
    ok(site.release, "POST", "/observations", sample_input())
    for name, points in (("A", ["a", "b"]), ("B", ["b", "c"])):
        ok(site.release, "POST", "/drafts", {
            "draft_id": name, "observation_version": "night:1", "point_ids": points, "viewport": FULL_VIEW,
        })
        ok(site.release, "POST", "/approvals", {"draft_id": name, "request_id": name})
    ok(site.release, "POST", "/sessions", {
        "session_id": "lecture", "station_id": "desk", "rows": 4, "columns": 4,
    })
    first = ok(site.release, "POST", "/changes", order("opening", "A"))
    ok(site.release, "POST", "/markers", {"station_id": "desk", "marker_id": "pointer", "pins": [P1]})
    return first


def main():
    with GuideSite() as site:
        first = prepare_sample(site)
        request = order("normal-change", "B")
        with pause(site.desk, "POST", "/changes", "after", drop=True) as gate:
            gate.proceed.set()
            try:
                site.release("POST", "/changes", request)
            except RemoteDisconnected:
                gate.wait()
            else:
                raise AssertionError("the fixture did not drop the successful reply")
        site.peer.cut.set()
        visible = ok(site.board, "GET", "/internal/stations/desk")
        receipt = ok(site.release, "GET", "/changes/normal-change")
        if (first["pins"] != [P1, P2] or visible["pins"] != [P1, P2, P3]
                or visible["approval_id"] != "B" or visible["sequence"] != first["sequence"] + 1
                or receipt != gate.receipt):
            raise AssertionError((first, visible, receipt))
        status, _ = site.release("GET", "/stations/desk")
        if status != 503:
            raise AssertionError(f"expected the peer link to be cut, got {status}")
        site.restart()
        if ok(site.release, "POST", "/changes", request) != receipt:
            raise AssertionError("restart changed the first receipt")
        handover = ok(site.release, "POST", "/sessions/close", {"session_id": "lecture", "handover_id": "shift"})
        if handover["receipts"] != [first, receipt]:
            raise AssertionError(handover)
        print(json.dumps({"before": first, "after": visible, "handover": handover}, ensure_ascii=False))


if __name__ == "__main__":
    main()
