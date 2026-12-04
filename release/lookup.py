from board.http import PeerResponseError, PeerUnavailable, resource_path
from release.approval import get_approval
from release.deliveries import get_delivery, record_verified_receipt


def pending_change(request_id):
    return 202, {'status': 'pending', 'request_id': request_id}


def _valid_surface(pins):
    if not isinstance(pins, list):
        return False
    pairs = []
    for pin in pins:
        if not isinstance(pin, list) or len(pin) != 2:
            return False
        if any(type(value) is not int or value < 0 for value in pin):
            return False
        pairs.append(tuple(pin))
    return pairs == sorted(set(pairs))


def verify_receipt(store, request_id, receipt):
    with store.write() as connection:
        delivery = get_delivery(connection, request_id)
        if delivery is None:
            raise KeyError(f'unknown change request {request_id}')
        if delivery.receipt is not None:
            return 200, delivery.receipt
        for field, value in delivery.request.to_record().items():
            if receipt.get(field) != value:
                return pending_change(request_id)
        approval = get_approval(connection, delivery.request.approval_id)
        sequence = receipt.get('sequence')
        if receipt.get('origin') != approval.origin() or type(sequence) is not int or sequence < 1:
            return pending_change(request_id)
        if not _valid_surface(receipt.get('pins')):
            return pending_change(request_id)
        record_verified_receipt(connection, request_id, receipt)
        return 200, receipt


def lookup(store, board, request_id):
    with store.read() as connection:
        delivery = get_delivery(connection, request_id)
    if delivery is None:
        raise KeyError(f'unknown change request {request_id}')
    if delivery.receipt is not None:
        return 200, delivery.receipt
    try:
        receipt = board.request('GET', resource_path('/internal/receipts', request_id))
    except PeerUnavailable:
        return pending_change(request_id)
    except PeerResponseError as error:
        if error.status == 404:
            return pending_change(request_id)
        raise
    return verify_receipt(store, request_id, receipt)
