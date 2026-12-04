import json
from dataclasses import asdict, dataclass

from layout.drafts import DraftStore
from session.stations import Conflict


@dataclass(frozen=True)
class Approval:
    approval_id: str
    draft_id: str
    draft_revision: int
    observation_version: str
    pins: list
    sources: list

    def to_record(self):
        return asdict(self)

    def origin(self):
        return {
            'draft_id': self.draft_id,
            'draft_revision': self.draft_revision,
            'observation_version': self.observation_version,
        }


def get_approval(connection, approval_id):
    row = connection.execute(
        'SELECT snapshot FROM approvals WHERE approval_id = ?', (approval_id,)
    ).fetchone()
    if row is None:
        raise KeyError(f'unknown approval {approval_id}')
    return Approval(**json.loads(row['snapshot']))


def approve(store, draft_id, request_id):
    with store.write() as connection:
        try:
            existing = get_approval(connection, request_id)
        except KeyError:
            existing = None
        if existing is not None:
            if existing.draft_id != draft_id:
                raise Conflict('approval request already belongs to another draft')
            return existing
        draft = DraftStore.get_current(connection, draft_id)
        approval = Approval(
            request_id, draft_id, draft['revision'], draft['observation_version'],
            draft['pins'], draft['sources'],
        )
        connection.execute(
            'INSERT INTO approvals (approval_id, snapshot) VALUES (?, ?)',
            (approval.approval_id, json.dumps(approval.to_record())),
        )
        return approval
