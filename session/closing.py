from board.activation import list_scene_activations
from session.handover import Handover, get_handover, get_scene_handover, save_handover
from session.stations import Conflict, get_session, mark_session_closed


def close_session(store, session_id, handover_id):
    with store.write() as connection:
        binding = get_session(connection, session_id)
        if binding is None:
            raise KeyError(f'unknown session {session_id}')
        existing = get_scene_handover(connection, session_id)
        if existing is not None:
            if existing.handover_id != handover_id:
                raise Conflict('session already has a different handover')
            return existing
        if binding.closed or get_handover(connection, handover_id) is not None:
            raise Conflict('handover cannot be bound to this session')
        receipts = [receipt.to_record() for receipt in list_scene_activations(connection, session_id)]
        handover = Handover(handover_id, session_id, binding.station_id, receipts)
        save_handover(connection, handover)
        mark_session_closed(connection, session_id)
        return handover
