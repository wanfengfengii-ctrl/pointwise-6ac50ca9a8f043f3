from board.http import PeerResponseError, PeerUnavailable, resource_path
from release.deliveries import list_unresolved
from session.stations import Conflict


def coordinate_close(store, board, session_id, handover_id):
    with store.write() as connection:
        intent = connection.execute(
            'SELECT handover_id FROM close_intents WHERE session_id = ?', (session_id,)
        ).fetchone()
        if intent is not None:
            if intent['handover_id'] != handover_id:
                raise Conflict('session already has a different close request')
        else:
            board.request('GET', resource_path('/internal/sessions', session_id))
            unresolved = list_unresolved(connection, session_id)
            if unresolved:
                return 202, {'status': 'pending', 'session_id': session_id, 'unresolved': unresolved}
            # Keep the admission barrier even if the board commits and its response is lost.
            connection.execute(
                'INSERT INTO close_intents (session_id, handover_id) VALUES (?, ?)', (session_id, handover_id)
            )
    try:
        result = board.request('POST', '/internal/close', {'session_id': session_id, 'handover_id': handover_id})
    except PeerUnavailable:
        return 202, {'status': 'pending', 'session_id': session_id, 'unresolved': []}
    except PeerResponseError as error:
        if error.status != 409:
            raise
        # A conflicting handover binding is durable at the board and cannot settle on retry.
        with store.write() as connection:
            connection.execute(
                'DELETE FROM close_intents WHERE session_id = ? AND handover_id = ?', (session_id, handover_id)
            )
        raise
    return 200, result
