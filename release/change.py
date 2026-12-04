from board.composition import normalize_pins
from board.http import PeerResponseError, PeerUnavailable, resource_path
from release.approval import get_approval
from release.deliveries import ChangeRequest, add_delivery, get_delivery
from release.lookup import pending_change, verify_receipt
from session.stations import Conflict, StationGrid


def admit_change(store, board, request_id, station_id, approval_id):
    with store.write() as connection:
        delivery = get_delivery(connection, request_id)
        if delivery is not None:
            request = delivery.request
            if (station_id, approval_id) != (request.station_id, request.approval_id):
                raise Conflict('change request already belongs to other parameters')
            return delivery
        approval = get_approval(connection, approval_id)
        binding = board.request('GET', resource_path('/internal/active', station_id))
        session_id = binding['session_id']
        registered = connection.execute(
            'SELECT 1 FROM guide_plans WHERE session_id = ?', (session_id,)
        ).fetchone()
        if registered is not None:
            raise Conflict('session has a registered guide plan; the change entry only replays existing receipts')
        closing = connection.execute(
            'SELECT 1 FROM close_intents WHERE session_id = ?', (session_id,)
        ).fetchone()
        if closing is not None:
            raise Conflict('session is closing')
        normalize_pins(approval.pins, StationGrid(binding['rows'], binding['columns']))
        return add_delivery(connection, ChangeRequest(request_id, station_id, session_id, approval_id))


def deliver_change(store, board, delivery):
    if delivery.receipt is not None:
        return 200, delivery.receipt
    request = delivery.request
    with store.read() as connection:
        approval = get_approval(connection, request.approval_id)
    command = {**request.to_record(), 'origin': approval.origin(), 'base_pins': approval.pins}
    try:
        receipt = board.request('POST', '/internal/activate', command)
    except PeerUnavailable:
        return pending_change(request.request_id)
    except PeerResponseError as error:
        if error.status >= 500:
            return pending_change(request.request_id)
        raise
    return verify_receipt(store, request.request_id, receipt)


def change(store, board, request_id, station_id, approval_id):
    delivery = admit_change(store, board, request_id, station_id, approval_id)
    return deliver_change(store, board, delivery)
