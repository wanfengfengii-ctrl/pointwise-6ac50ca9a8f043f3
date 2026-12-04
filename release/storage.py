import sqlite3
from contextlib import contextmanager


class ReleaseStore:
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
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    snapshot TEXT NOT NULL
                )
            ''')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS deliveries (
                    request_id TEXT PRIMARY KEY,
                    station_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    approval_id TEXT NOT NULL REFERENCES approvals(approval_id),
                    receipt TEXT
                )
            ''')
            connection.execute('''
                CREATE INDEX IF NOT EXISTS deliveries_pending_by_session
                ON deliveries (session_id, request_id) WHERE receipt IS NULL
            ''')
            connection.execute('''
                CREATE TABLE IF NOT EXISTS close_intents (
                    session_id TEXT PRIMARY KEY,
                    handover_id TEXT NOT NULL
                )
            ''')
