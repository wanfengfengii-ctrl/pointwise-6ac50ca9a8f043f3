import argparse
import json
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer

from board.http import JsonHandler, LOOPBACK, PeerResponseError, PeerUnavailable, identifier, resource_key, resource_path
from layout.drafts import DraftStore
from layout.proof import build_proof
from observations.catalog import ObservationCatalog
from observations.ingest import ingest
from release.approval import approve, get_approval
from release.change import change
from release.guide import (
    get_plan_progress as get_guide_plan,
    get_slip,
    install_plan as install_guide_plan,
    parse_plan_action,
    reconcile_plan as reconcile_guide_plan,
    register_plan,
    issue_slip,
)
from release.lookup import lookup
from release.storage import ReleaseStore
from session.coordination import coordinate_close


class BoardClient:
    def __init__(self, port, timeout=20):
        self.port = port
        self.timeout = timeout

    def request(self, method, path, body=None):
        connection = HTTPConnection(LOOPBACK, self.port, timeout=self.timeout)
        try:
            if body is None:
                connection.request(method, path)
            else:
                connection.request(method, path, json.dumps(body), {'Content-Type': 'application/json'})
            response = connection.getresponse()
            status = response.status
            payload = json.loads(response.read())
        except (OSError, HTTPException, ValueError) as error:
            raise PeerUnavailable('could not read a board response') from error
        finally:
            connection.close()
        if not isinstance(payload, dict):
            raise PeerUnavailable('board response was not a JSON object')
        if status != 200:
            raise PeerResponseError(status, payload)
        return payload


class ReleaseHandler(JsonHandler):
    def do_GET(self):
        self.respond(self._get)

    def do_POST(self):
        self.respond(self._post, post=True)

    def _get(self, path):
        store = self.server.store
        board = self.server.board
        slip_request_id = resource_key(path, '/guide-slips')
        if slip_request_id is not None:
            return get_slip(store, slip_request_id)
        guide_plan_id = resource_key(path, '/guide-plans')
        if guide_plan_id is not None:
            return get_guide_plan(store, guide_plan_id)
        for public, internal in (('/stations', '/internal/stations'), ('/handovers', '/internal/handovers')):
            key = resource_key(path, public)
            if key is not None:
                return board.request('GET', resource_path(internal, key))
        request_id = resource_key(path, '/changes')
        if request_id is not None:
            return lookup(store, board, request_id)
        with store.read() as connection:
            version = resource_key(path, '/observations')
            if version is not None:
                return ObservationCatalog.get_revision(connection, version).to_record()
            draft_id = resource_key(path, '/drafts')
            if draft_id is not None:
                return DraftStore.get_current(connection, draft_id)
            approval_id = resource_key(path, '/approvals')
            if approval_id is not None:
                return get_approval(connection, approval_id).to_record()
        raise KeyError('unknown route')

    def _post(self, path, body):
        store = self.server.store
        board = self.server.board
        if path == '/guide-plans':
            return register_plan(store, board, body)
        if path == '/guide-slips':
            return issue_slip(store, body)
        plan_action = parse_plan_action(path)
        if plan_action is not None:
            plan_id, action = plan_action
            if action == 'install':
                return install_guide_plan(store, board, plan_id)
            return reconcile_guide_plan(store, board, plan_id)
        if path == '/observations':
            return ingest(store, identifier(body.get('observation_id')), body.get('points')).to_record()
        if path == '/drafts':
            draft_id = identifier(body.get('draft_id'))
            version = identifier(body.get('observation_version'), limit=160)
            with store.write() as connection:
                proof = build_proof(connection, version, body.get('point_ids'), body.get('viewport'))
                return DraftStore.save_revision(connection, draft_id, proof)
        if path == '/approvals':
            return approve(store, identifier(body.get('draft_id')), identifier(body.get('request_id'))).to_record()
        if path == '/sessions':
            return board.request('POST', '/internal/open', {
                'session_id': identifier(body.get('session_id')),
                'station_id': identifier(body.get('station_id')),
                'rows': body.get('rows'),
                'columns': body.get('columns'),
            })
        if path == '/changes':
            return change(
                store, board, identifier(body.get('request_id')),
                identifier(body.get('station_id')), identifier(body.get('approval_id')),
            )
        if path == '/markers':
            return board.request('POST', '/internal/mark', {
                'station_id': identifier(body.get('station_id')),
                'marker_id': identifier(body.get('marker_id')),
                'pins': body.get('pins'),
            })
        if path == '/sessions/close':
            return coordinate_close(
                store, board, identifier(body.get('session_id')), identifier(body.get('handover_id')),
            )
        raise KeyError('unknown route')


def serve_release(db_path, board_port, port=0):
    store = ReleaseStore(db_path)
    store.initialize()
    with store.write() as connection:
        ObservationCatalog.initialize(connection)
        DraftStore.initialize(connection)
    server = ThreadingHTTPServer((LOOPBACK, port), ReleaseHandler)
    server.store = store
    server.board = BoardClient(board_port)
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the loopback star chart release service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8170)
    parser.add_argument('--board-port', type=int, default=8171)
    args = parser.parse_args()
    with serve_release(args.db, args.board_port, args.port) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
