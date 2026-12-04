from dataclasses import dataclass


class Conflict(Exception):
    pass


@dataclass(frozen=True)
class StationGrid:
    rows: int
    columns: int

    def __post_init__(self):
        for span in (self.rows, self.columns):
            if type(span) is not int or not 1 <= span <= 2**63 - 1:
                raise ValueError('station spans must be positive SQLite integers')

    def contains(self, row, column):
        return (
            type(row) is int and type(column) is int
            and 0 <= row < self.rows and 0 <= column < self.columns
        )


@dataclass(frozen=True)
class StationBinding:
    session_id: str
    station_id: str
    grid: StationGrid
    closed: bool

    def to_record(self):
        return {
            'session_id': self.session_id,
            'station_id': self.station_id,
            'rows': self.grid.rows,
            'columns': self.grid.columns,
            'status': 'closed' if self.closed else 'open',
        }


def initialize_sessions(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            station_id TEXT NOT NULL,
            rows INTEGER NOT NULL,
            columns INTEGER NOT NULL,
            closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1))
        )
    ''')
    connection.execute('''
        CREATE UNIQUE INDEX IF NOT EXISTS one_open_session_per_station
        ON sessions (station_id) WHERE closed = 0
    ''')


def _binding(row):
    if row is None:
        return None
    return StationBinding(
        row['session_id'], row['station_id'], StationGrid(row['rows'], row['columns']), bool(row['closed'])
    )


def get_active_binding(connection, station_id):
    row = connection.execute(
        'SELECT * FROM sessions WHERE station_id = ? AND closed = 0', (station_id,)
    ).fetchone()
    return _binding(row)


def get_session(connection, session_id):
    row = connection.execute('SELECT * FROM sessions WHERE session_id = ?', (session_id,)).fetchone()
    return _binding(row)


def bind_station(connection, session_id, station_id, grid):
    if get_session(connection, session_id) is not None:
        raise Conflict('session identifier already exists')
    if get_active_binding(connection, station_id) is not None:
        raise Conflict('station already has an open session')
    connection.execute(
        'INSERT INTO sessions (session_id, station_id, rows, columns) VALUES (?, ?, ?, ?)',
        (session_id, station_id, grid.rows, grid.columns),
    )
    return StationBinding(session_id, station_id, grid, False)


def mark_session_closed(connection, session_id):
    connection.execute('UPDATE sessions SET closed = 1 WHERE session_id = ?', (session_id,))
