import json

from layout.proof import Proof


class DraftStore:
    @staticmethod
    def initialize(connection):
        connection.execute('''
            CREATE TABLE IF NOT EXISTS drafts (
                draft_id TEXT PRIMARY KEY,
                revision INTEGER NOT NULL,
                proof TEXT NOT NULL
            )
        ''')

    @staticmethod
    def save_revision(connection, draft_id, proof):
        record = proof.to_record()
        row = connection.execute(
            'SELECT revision FROM drafts WHERE draft_id = ?', (draft_id,)
        ).fetchone()
        revision = 1 if row is None else row['revision'] + 1
        connection.execute('''
            INSERT INTO drafts (draft_id, revision, proof) VALUES (?, ?, ?)
            ON CONFLICT(draft_id) DO UPDATE SET revision = excluded.revision, proof = excluded.proof
        ''', (draft_id, revision, json.dumps(record)))
        return {'draft_id': draft_id, 'revision': revision, **record}

    @staticmethod
    def get_current(connection, draft_id):
        row = connection.execute(
            'SELECT revision, proof FROM drafts WHERE draft_id = ?', (draft_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f'unknown draft {draft_id}')
        proof = Proof.from_record(json.loads(row['proof']))
        return {'draft_id': draft_id, 'revision': row['revision'], **proof.to_record()}
