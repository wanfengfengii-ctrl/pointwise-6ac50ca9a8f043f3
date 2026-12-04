import json

from board.composition import compose_pins, normalize_pins
from board.storage import read_installed_base
from session.stations import Conflict, get_active_binding


def read_marker_pins(connection, session_id):
    rows = connection.execute('SELECT pins FROM markers WHERE session_id = ?', (session_id,))
    return [json.loads(row['pins']) for row in rows]


def mark(store, station_id, marker_id, pins):
    with store.write() as connection:
        surface = read_installed_base(connection, station_id)
        binding = get_active_binding(connection, station_id)
        if binding is None:
            raise Conflict('station has no open session')
        normalized = normalize_pins(pins, binding.grid)
        if normalized:
            connection.execute('''
                INSERT INTO markers (session_id, marker_id, pins) VALUES (?, ?, ?)
                ON CONFLICT(session_id, marker_id) DO UPDATE SET pins = excluded.pins
            ''', (binding.session_id, marker_id, json.dumps(normalized)))
        else:
            connection.execute(
                'DELETE FROM markers WHERE session_id = ? AND marker_id = ?', (binding.session_id, marker_id)
            )
        marker_groups = read_marker_pins(connection, binding.session_id)
        return {
            'station_id': station_id,
            'session_id': binding.session_id,
            'approval_id': surface['approval_id'],
            'sequence': surface['sequence'],
            'pins': compose_pins(json.loads(surface['base_pins']), marker_groups),
        }
