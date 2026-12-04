"""Loopback fixture for exercising the two services independently."""
import json
from contextlib import ExitStack, contextmanager
from http.client import HTTPException, RemoteDisconnected
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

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


def legacy_demo():
    """The original ordinary-change, lost-reply and handover demonstration."""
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
        # Keep the original machine-readable demo line unchanged.
        print(json.dumps({"before": first, "after": visible, "handover": handover}, ensure_ascii=False))
        return handover


def guide_drill():
    """GUIDE_SLIPS.md 演练输入: register one replacement, sign a slips, survive
    a lost reply and a cut link, collect both a papers, swap B once and reopen."""
    summary = {}
    with GuideSite() as site:
        opening = prepare_sample(site)
        summary["opening"] = opening

        plan = ok(site.release, "POST", "/guide-plans", {
            "plan_id": "plan-1", "session_id": "lecture",
            "current_request_id": "opening", "target_approval_id": "B",
        })
        if plan != {"plan_id": "plan-1", "session_id": "lecture",
                    "current_request_id": "opening", "target_approval_id": "B"}:
            raise AssertionError(plan)
        ok(site.release, "POST", "/guide-plans", dict(plan))

        slip_a1 = ok(site.release, "POST", "/guide-slips", {
            "plan_id": "plan-1", "request_id": "slip-a-1", "point_id": "a"})
        if slip_a1["point"] != {"observation_version": "night:1", "point_id": "a",
                                "row": 0, "column": 0, "source": "guide A"} or slip_a1["pin"] != P1:
            raise AssertionError(slip_a1)

        with pause(site.desk, "POST", "/guide-slips", "after", drop=True) as gate:
            gate.proceed.set()
            try:
                site.release("POST", "/guide-slips", {
                    "plan_id": "plan-1", "request_id": "slip-a-2", "point_id": "a"})
            except RemoteDisconnected:
                gate.wait()
            else:
                raise AssertionError("the fixture did not drop the second slip reply")
        slip_a2 = ok(site.release, "GET", "/guide-slips/slip-a-2")
        if slip_a2 != gate.receipt or slip_a1["slip_id"] == slip_a2["slip_id"]:
            raise AssertionError(("lost-reply slip recovery", slip_a2, gate.receipt))
        summary["slips_a"] = [slip_a1, slip_a2]

        install = ok(site.release, "POST", "/guide-plans/plan-1/install", {})
        if install != {"plan_id": "plan-1", "installed": True}:
            raise AssertionError(install)
        ok(site.release, "POST", "/guide-plans/plan-1/install", {})

        site.peer.cut.set()
        return_a1 = ok(site.board, "POST", "/guide-returns", {
            "plan_id": "plan-1", "request_id": "return-a-1", "slip_id": slip_a1["slip_id"]})
        if ok(site.board, "POST", "/guide-returns", {
                "plan_id": "plan-1", "request_id": "return-a-1", "slip_id": slip_a1["slip_id"]}) != return_a1:
            raise AssertionError("same return number did not replay the receipt")

        status, blocked = site.board("POST", "/guide-swaps",
                                     {"plan_id": "plan-1", "request_id": "swap-1"})
        if status != 202 or blocked != {"status": "pending", "request_id": "swap-1"}:
            raise AssertionError(("blocked swap", status, blocked))
        visible = ok(site.board, "GET", "/internal/stations/desk")
        if (visible["approval_id"], visible["sequence"], visible["pins"]) != ("A", 1, [P1, P2]):
            raise AssertionError(visible)

        slip_b = ok(site.release, "POST", "/guide-slips", {
            "plan_id": "plan-1", "request_id": "slip-b-1", "point_id": "b"})
        if (slip_b["point"]["point_id"], slip_b["pin"]) != ("b", P2):
            raise AssertionError(slip_b)
        summary["slip_b_during_cut"] = slip_b

        return_a2 = ok(site.board, "POST", "/guide-returns", {
            "plan_id": "plan-1", "request_id": "return-a-2", "slip_id": slip_a2["slip_id"]})
        status, swap = site.board("POST", "/guide-swaps",
                                  {"plan_id": "plan-1", "request_id": "swap-1"})
        if status != 200:
            raise AssertionError(("swap", status, swap))
        if swap["receipt"]["pins"] != [P1, P2, P3] or swap["receipt"]["sequence"] != 2 \
                or swap["receipt"]["approval_id"] != "B" or swap["returns"] != [return_a1, return_a2]:
            raise AssertionError(swap)
        summary["swap"] = swap

        current = ok(site.board, "POST", "/internal/mark", {
            "station_id": "desk", "marker_id": "pointer", "pins": []})
        if current["pins"] != [P2, P3] or swap["receipt"]["pins"] != [P1, P2, P3]:
            raise AssertionError(("marker removal must not rewrite the first receipt", current, swap))

        site.peer.cut.clear()
        desk_plan = ok(site.release, "GET", "/guide-plans/plan-1")
        if desk_plan["swap"] is not None:
            raise AssertionError("a read-only plan query must not reconcile the swap")
        status, deferred = site.release("POST", "/guide-slips", {
            "plan_id": "plan-1", "request_id": "slip-c-1", "point_id": "c"})
        if status != 202:
            raise AssertionError(("c before reconcile", status, deferred))
        reconciled = ok(site.release, "POST", "/guide-plans/plan-1/reconcile", {})
        if reconciled != swap:
            raise AssertionError(("reconcile", reconciled, swap))
        slip_c = ok(site.release, "POST", "/guide-slips", {
            "plan_id": "plan-1", "request_id": "slip-c-1", "point_id": "c"})
        if (slip_c["pin"], slip_c["point"]["source"]) != (P3, "guide C"):
            raise AssertionError(slip_c)
        summary["slip_c"] = slip_c

        site.restart()
        for path, expected in (
            ("/guide-slips/slip-a-1", slip_a1),
            ("/guide-slips/slip-a-2", slip_a2),
            ("/guide-slips/slip-b-1", slip_b),
            ("/guide-slips/slip-c-1", slip_c),
        ):
            if ok(site.release, "GET", path) != expected:
                raise AssertionError(("replay slip", path))
        if ok(site.board, "GET", "/guide-returns/return-a-1") != return_a1 \
                or ok(site.board, "GET", "/guide-returns/return-a-2") != return_a2 \
                or ok(site.board, "GET", "/guide-swaps/swap-1") != swap:
            raise AssertionError("table receipts did not survive restart")
        handover = ok(site.release, "POST", "/sessions/close",
                      {"session_id": "lecture", "handover_id": "shift"})
        if [r["request_id"] for r in handover["receipts"]] != ["opening", "swap-1"] \
                or [r["approval_id"] for r in handover["receipts"]] != ["A", "B"]:
            raise AssertionError(handover)
        summary["handover"] = handover
    print("GUIDE_DRILL PASS " + json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return summary


def guide_interleave_drill():
    """Second 演练输入 paragraph: blocking first-signing interleaved with install,
    plus a signing still pending when the swap settles."""
    with GuideSite() as site:
        prepare_sample(site)
        ok(site.release, "POST", "/guide-plans", {
            "plan_id": "plan-i", "session_id": "lecture",
            "current_request_id": "opening", "target_approval_id": "B"})

        # A blocking a signing commits (reply lost) before install: it must block.
        with pause(site.desk, "POST", "/guide-slips", "after", drop=True) as gate:
            gate.proceed.set()
            try:
                site.release("POST", "/guide-slips", {
                    "plan_id": "plan-i", "request_id": "slip-i-a", "point_id": "a"})
            except RemoteDisconnected:
                gate.wait()
            else:
                raise AssertionError("expected the blocking slip reply to be dropped")
        slip = ok(site.release, "GET", "/guide-slips/slip-i-a")

        # The install success reply is lost too; re-applying verifies the installation.
        with pause(site.desk, "POST", "/guide-plans/plan-i/install", "after", drop=True) as gate:
            gate.proceed.set()
            try:
                site.release("POST", "/guide-plans/plan-i/install", {})
            except RemoteDisconnected:
                gate.wait()
            else:
                raise AssertionError("expected the install reply to be dropped")
        if ok(site.release, "POST", "/guide-plans/plan-i/install", {}) != {"plan_id": "plan-i", "installed": True}:
            raise AssertionError("install retry did not confirm")

        site.peer.cut.set()
        status, _ = site.board("POST", "/guide-swaps", {"plan_id": "plan-i", "request_id": "swap-i"})
        if status != 202:
            raise AssertionError(f"committed lost-reply slip must block, got {status}")
        ok(site.board, "POST", "/guide-returns", {
            "plan_id": "plan-i", "request_id": "return-i", "slip_id": slip["slip_id"]})
        status, swap = site.board("POST", "/guide-swaps", {"plan_id": "plan-i", "request_id": "swap-i"})
        if status != 200 or [r["request_id"] for r in swap["returns"]] != ["return-i"]:
            raise AssertionError(("interleave committed case", status, swap))
        site.peer.cut.clear()
        ok(site.release, "POST", "/guide-plans/plan-i/reconcile", {})

        # A signing still held at the caller relay when the swap settles must not
        # afterwards create an A-point slip against the reconciled B chart.
        ok(site.release, "POST", "/sessions", {
            "session_id": "lecture-i2", "station_id": "desk-i2", "rows": 4, "columns": 4})
        ok(site.release, "POST", "/changes", order("opening-i2", "A", "desk-i2"))
        ok(site.release, "POST", "/guide-plans", {
            "plan_id": "plan-i2", "session_id": "lecture-i2",
            "current_request_id": "opening-i2", "target_approval_id": "B"})
        ok(site.release, "POST", "/guide-plans/plan-i2/install", {})

        holder = {}
        thread = Thread(target=lambda: holder.update(result=site.release("POST", "/guide-slips", {
            "plan_id": "plan-i2", "request_id": "slip-pending-a", "point_id": "a"})))
        with pause(site.desk, "POST", "/guide-slips", "before") as gate:
            thread.start()
            gate.wait()
            status, swap2 = site.board("POST", "/guide-swaps", {
                "plan_id": "plan-i2", "request_id": "swap-i2"})
            if status != 200 or swap2["returns"] != [] or swap2["receipt"]["pins"] != [P2, P3]:
                raise AssertionError(("pending race swap", status, swap2))
            if ok(site.release, "POST", "/guide-plans/plan-i2/reconcile", {}) != swap2:
                raise AssertionError("reconcile of race swap failed")
            gate.proceed.set()
            thread.join(20)
        if thread.is_alive() or holder["result"][0] != 409:
            raise AssertionError(("late A signing must be refused after reconcile", holder))
        if site.release("GET", "/guide-slips/slip-pending-a")[0] != 404:
            raise AssertionError("the pending signing must not have produced a slip")
    print("GUIDE_INTERLEAVE PASS")


def main():
    legacy_demo()
    guide_drill()
    guide_interleave_drill()
    print("GUIDE_FIXTURE_ALL_PASS")


if __name__ == "__main__":
    main()
