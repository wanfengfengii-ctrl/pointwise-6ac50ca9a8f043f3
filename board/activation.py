import json
from dataclasses import asdict, dataclass

from board.composition import compose_pins, normalize_pins
from board.markers import read_marker_pins
from board.storage import read_installed_base
from session.stations import Conflict, get_session


@dataclass(frozen=True)
class ActivationReceipt:
    request_id: str
    station_id: str
    session_id: str
    approval_id: str
    origin: dict
    sequence: int
    pins: list

    def to_record(self):
        return asdict(self)


def _validate_origin(origin):
    if not isinstance(origin, dict) or set(origin) != {'draft_id', 'draft_revision', 'observation_version'}:
        raise ValueError('origin must identify the approved draft revision and observation version')
    if any(not isinstance(origin[field], str) or not origin[field] for field in ('draft_id', 'observation_version')):
        raise ValueError('invalid origin identifiers')
    if type(origin['draft_revision']) is not int or origin['draft_revision'] < 1:
        raise ValueError('invalid origin revision')


def activate(store, *, request_id, station_id, session_id, approval_id, origin, base_pins):
    _validate_origin(origin)
    with store.write() as connection:
        return activate_on_connection(
            connection,
            request_id=request_id, station_id=station_id, session_id=session_id,
            approval_id=approval_id, origin=origin, base_pins=base_pins,
        )


def activate_on_connection(connection, *, request_id, station_id, session_id,
                           approval_id, origin, base_pins):
    binding = get_session(connection, session_id)
    if binding is None or binding.station_id != station_id:
        raise Conflict('change must refer to its original station and session')
    base = normalize_pins(base_pins, binding.grid)
    existing = connection.execute(
        'SELECT base_pins, receipt FROM activations WHERE request_id = ?', (request_id,)
    ).fetchone()
    if existing is not None:
        receipt = ActivationReceipt(**json.loads(existing['receipt']))
        if (receipt.station_id, receipt.session_id, receipt.approval_id, receipt.origin) != (
            station_id, session_id, approval_id, origin
        ) or json.loads(existing['base_pins']) != base:
            raise Conflict('activation request already has other parameters')
        return receipt
    if binding.closed:
        raise Conflict('session is closed')
    surface = read_installed_base(connection, station_id)
    if surface['session_id'] != session_id:
        raise Conflict('station is bound to a different session')
    sequence = surface['sequence'] + 1
    marker_groups = read_marker_pins(connection, session_id)
    receipt = ActivationReceipt(
        request_id, station_id, session_id, approval_id, origin, sequence, compose_pins(base, marker_groups)
    )
    encoded_base = json.dumps(base)
    connection.execute(
        'UPDATE surfaces SET approval_id = ?, base_pins = ?, sequence = ? WHERE station_id = ?',
        (approval_id, encoded_base, sequence, station_id),
    )
    connection.execute('''
        INSERT INTO activations (request_id, station_id, session_id, sequence, base_pins, receipt)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (request_id, station_id, session_id, sequence, encoded_base, json.dumps(receipt.to_record())))
    return receipt


def get_first_receipt(connection, request_id):
    row = connection.execute('SELECT receipt FROM activations WHERE request_id = ?', (request_id,)).fetchone()
    if row is None:
        raise KeyError(f'no activation receipt for {request_id}')
    return ActivationReceipt(**json.loads(row['receipt']))


def list_scene_activations(connection, session_id):
    rows = connection.execute(
        'SELECT receipt FROM activations WHERE session_id = ? ORDER BY sequence', (session_id,)
    )
    return [ActivationReceipt(**json.loads(row['receipt'])) for row in rows]
