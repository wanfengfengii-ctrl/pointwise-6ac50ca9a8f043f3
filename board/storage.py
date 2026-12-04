import sqlite3
from contextlib import contextmanager


class BoardStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _transaction(self, begin):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute(begin)
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def read(self):
        return self._transaction('BEGIN')

    def write(self):
        return self._transaction('BEGIN IMMEDIATE')

    def initialize(self):
        with self.write() as connection:
            connection.execute('''
                CREATE TABLE IF NOT EXISTS surfaces (
                    station_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    approval_id TEXT,
                    base_pins TEXT NOT NULL,
                    sequence INTEGER NOT NULL
                )
            ''')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS markers (
                    session_id TEXT NOT NULL,
                    marker_id TEXT NOT NULL,
                    pins TEXT NOT NULL,
                    PRIMARY KEY (session_id, marker_id)
                )
            ''')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS activations (
                    request_id TEXT PRIMARY KEY,
                    station_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    base_pins TEXT NOT NULL,
                    receipt TEXT NOT NULL,
                    UNIQUE (station_id, sequence)
                )
            ''')
            connection.execute('''
                CREATE INDEX IF NOT EXISTS activations_by_session ON activations (session_id, sequence)
            ''')


def start_scene_surface(connection, station_id, session_id):
    connection.execute('''
        INSERT INTO surfaces (station_id, session_id, approval_id, base_pins, sequence)
        VALUES (?, ?, NULL, '[]', 0)
        ON CONFLICT(station_id) DO UPDATE SET
            session_id = excluded.session_id, approval_id = NULL, base_pins = '[]'
    ''', (station_id, session_id))


def read_installed_base(connection, station_id):
    row = connection.execute(
        'SELECT session_id, approval_id, base_pins, sequence FROM surfaces WHERE station_id = ?',
        (station_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f'unknown station {station_id}')
    return row
