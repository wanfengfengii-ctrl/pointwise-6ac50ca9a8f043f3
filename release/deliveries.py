import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ChangeRequest:
    request_id: str
    station_id: str
    session_id: str
    approval_id: str

    def to_record(self):
        return asdict(self)


@dataclass(frozen=True)
class DeliveryRecord:
    request: ChangeRequest
    receipt: dict | None


def get_delivery(connection, request_id):
    row = connection.execute(
        'SELECT request_id, station_id, session_id, approval_id, receipt FROM deliveries WHERE request_id = ?',
        (request_id,),
    ).fetchone()
    if row is None:
        return None
    request = ChangeRequest(row['request_id'], row['station_id'], row['session_id'], row['approval_id'])
    receipt = None if row['receipt'] is None else json.loads(row['receipt'])
    return DeliveryRecord(request, receipt)


def add_delivery(connection, request):
    connection.execute('''
        INSERT INTO deliveries (request_id, station_id, session_id, approval_id)
        VALUES (:request_id, :station_id, :session_id, :approval_id)
    ''', request.to_record())
    return DeliveryRecord(request, None)


def record_verified_receipt(connection, request_id, receipt):
    connection.execute(
        'UPDATE deliveries SET receipt = ? WHERE request_id = ? AND receipt IS NULL',
        (json.dumps(receipt), request_id),
    )


def list_unresolved(connection, session_id):
    rows = connection.execute('''
        SELECT request_id FROM deliveries
        WHERE session_id = ? AND receipt IS NULL ORDER BY request_id
    ''', (session_id,))
    return [row['request_id'] for row in rows]
