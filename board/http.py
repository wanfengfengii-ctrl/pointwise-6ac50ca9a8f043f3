import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

from board.activation import activate, get_first_receipt
from board.display import display
from board.guide import (
    get_plan_progress as get_guide_plan,
    get_return_receipt,
    get_swap_result,
    install_plan as install_guide_plan,
    return_slip as return_guide_slip,
    swap_plan as swap_guide_plan,
)
from board.markers import mark
from board.storage import BoardStore, read_installed_base
from session.closing import close_session
from session.handover import get_handover, initialize_handovers
from session.opening import open_session
from session.stations import Conflict, get_active_binding, get_session, initialize_sessions

LOOPBACK = '127.0.0.1'
MAX_BODY_BYTES = 1_048_576


class PeerUnavailable(Exception):
    pass


class PeerResponseError(Exception):
    def __init__(self, status, payload):
        super().__init__(payload.get('message', 'board request failed'))
        self.status = status
        self.payload = payload


def identifier(value, limit=128):
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or value != value.strip() or not value.isprintable()):
        raise ValueError('expected a nonempty printable identifier without surrounding whitespace')
    return value


def resource_path(prefix, key):
    return f'{prefix}/{quote(key, safe="")}'


def resource_key(path, prefix):
    head = f'{prefix}/'
    if not path.startswith(head):
        return None
    suffix = path[len(head):]
    if '/' in suffix:
        return None
    return identifier(unquote(suffix, errors='strict'), limit=160)


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def read_object(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError as error:
            raise ValueError('invalid Content-Length') from error
        if not 0 < size <= MAX_BODY_BYTES:
            raise ValueError('expected a JSON body of at most 1 MiB')
        body = json.loads(self.rfile.read(size))
        if not isinstance(body, dict):
            raise ValueError('request body must be a JSON object')
        return body

    def respond(self, operation, *, post=False):
        try:
            path = urlsplit(self.path).path
            outcome = operation(path, self.read_object()) if post else operation(path)
            if outcome is None:
                self.close_connection = True
                return
            status, payload = outcome if isinstance(outcome, tuple) else (200, outcome)
        except KeyError as error:
            status, payload = 404, {'error': 'not_found', 'message': str(error.args[0])}
        except ValueError as error:
            status, payload = 400, {'error': 'invalid_input', 'message': str(error)}
        except Conflict as error:
            status, payload = 409, {'error': 'conflict', 'message': str(error)}
        except PeerResponseError as error:
            status, payload = error.status, error.payload
        except PeerUnavailable as error:
            status, payload = 503, {'error': 'board_unavailable', 'message': str(error)}
        encoded = json.dumps(payload).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True


class BoardHandler(JsonHandler):
    def do_GET(self):
        self.respond(self._get)

    def do_POST(self):
        self.respond(self._post, post=True)

    def _get(self, path):
        store = self.server.store
        guide_plan_id = resource_key(path, '/guide-plans')
        if guide_plan_id is not None:
            return get_guide_plan(store, guide_plan_id)
        guide_return_id = resource_key(path, '/guide-returns')
        if guide_return_id is not None:
            return get_return_receipt(store, guide_return_id)
        guide_swap_id = resource_key(path, '/guide-swaps')
        if guide_swap_id is not None:
            return get_swap_result(store, guide_swap_id)
        station_id = resource_key(path, '/internal/stations')
        if station_id is not None:
            return display(store, station_id).to_record()
        with store.read() as connection:
            station_id = resource_key(path, '/internal/active')
            if station_id is not None:
                binding = get_active_binding(connection, station_id)
                if binding is None:
                    read_installed_base(connection, station_id)
                    raise Conflict('station has no open session')
                return binding.to_record()
            session_id = resource_key(path, '/internal/sessions')
            if session_id is not None:
                binding = get_session(connection, session_id)
                if binding is None:
                    raise KeyError(f'unknown session {session_id}')
                return binding.to_record()
            request_id = resource_key(path, '/internal/receipts')
            if request_id is not None:
                return get_first_receipt(connection, request_id).to_record()
            handover_id = resource_key(path, '/internal/handovers')
            if handover_id is not None:
                handover = get_handover(connection, handover_id)
                if handover is None:
                    raise KeyError(f'unknown handover {handover_id}')
                return handover.to_record()
        raise KeyError('unknown route')

    def _post(self, path, body):
        store = self.server.store
        if path == '/guide-returns':
            return return_guide_slip(store, body)
        if path == '/guide-swaps':
            return swap_guide_plan(store, body)
        if path == '/internal/guide-install':
            return install_guide_plan(store, body)
        if path == '/internal/open':
            return open_session(
                store, identifier(body.get('session_id')), identifier(body.get('station_id')),
                body.get('rows'), body.get('columns'),
            ).to_record()
        if path == '/internal/mark':
            return mark(store, identifier(body.get('station_id')), identifier(body.get('marker_id')), body.get('pins'))
        if path == '/internal/activate':
            return activate(
                store,
                request_id=identifier(body.get('request_id')),
                station_id=identifier(body.get('station_id')),
                session_id=identifier(body.get('session_id')),
                approval_id=identifier(body.get('approval_id')),
                origin=body.get('origin'),
                base_pins=body.get('base_pins'),
            ).to_record()
        if path == '/internal/close':
            return close_session(
                store, identifier(body.get('session_id')), identifier(body.get('handover_id')),
            ).to_record()
        raise KeyError('unknown route')


def serve_board(db_path, port=0):
    store = BoardStore(db_path)
    store.initialize()
    with store.write() as connection:
        initialize_sessions(connection)
        initialize_handovers(connection)
    server = ThreadingHTTPServer((LOOPBACK, port), BoardHandler)
    server.store = store
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the loopback tactile board simulator')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8171)
    args = parser.parse_args()
    with serve_board(args.db, args.port) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
