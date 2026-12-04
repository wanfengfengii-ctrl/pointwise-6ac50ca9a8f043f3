import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Handover:
    handover_id: str
    session_id: str
    station_id: str
    receipts: list[dict]

    def to_record(self):
        return asdict(self)


def initialize_handovers(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS handovers (
            handover_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL UNIQUE,
            snapshot TEXT NOT NULL
        )
    ''')


def save_handover(connection, handover):
    connection.execute(
        'INSERT INTO handovers (handover_id, session_id, snapshot) VALUES (?, ?, ?)',
        (handover.handover_id, handover.session_id, json.dumps(handover.to_record())),
    )


def _from_row(row):
    return None if row is None else Handover(**json.loads(row['snapshot']))


def get_handover(connection, handover_id):
    row = connection.execute('SELECT snapshot FROM handovers WHERE handover_id = ?', (handover_id,)).fetchone()
    return _from_row(row)


def get_scene_handover(connection, session_id):
    row = connection.execute('SELECT snapshot FROM handovers WHERE session_id = ?', (session_id,)).fetchone()
    return _from_row(row)
