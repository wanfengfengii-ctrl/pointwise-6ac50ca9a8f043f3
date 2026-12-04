"""Touch-table side of a registered whole-chart replacement.

The board owns the durable installation basis, the physical slip receipts and
the actual replacement activation.  Once a plan is installed the table can
collect blocking slips and swap the chart without any link to the release
(service) side.
"""
import json

from board.activation import activate_on_connection
from session.stations import Conflict, get_session


def _require_id(value, limit=160):
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or value != value.strip() or not value.isprintable()):
        raise ValueError('expected a nonempty printable identifier without surrounding whitespace')
    return value


def _valid_pin(pin):
    return (
        isinstance(pin, list) and len(pin) == 2
        and type(pin[0]) is int and type(pin[1]) is int
        and pin[0] >= 0 and pin[1] >= 0
    )


def _get_plan_row(connection, plan_id):
    row = connection.execute(
        'SELECT plan_id, session_id, current_request_id, target_approval_id, '
        'target_snapshot, swap_request_id, swap_result FROM guide_plans WHERE plan_id = ?',
        (plan_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f'unknown guide plan {plan_id}')
    return row


def _target_star_pins(target):
    """Star identity (observation version + point id) -> approved pin in B."""
    mapping = {}
    for source in target.get('sources', []):
        pin = tuple(source['pin'])
        for point in source.get('points', []):
            mapping[(point.get('observation_version'), point.get('point_id'))] = pin
    return mapping


def install_plan(store, payload):
    if not isinstance(payload, dict):
        raise ValueError('guide install body must be a JSON object')
    plan = payload.get('plan')
    target = payload.get('target_approval')
    slips = payload.get('slips')
    if not isinstance(plan, dict) or not isinstance(target, dict) or not isinstance(slips, list):
        raise ValueError('guide install payload needs plan, target_approval and slips')
    plan_id = _require_id(plan.get('plan_id'))
    session_id = _require_id(plan.get('session_id'))
    current_request_id = _require_id(plan.get('current_request_id'))
    target_approval_id = _require_id(plan.get('target_approval_id'))
    if target.get('approval_id') != target_approval_id:
        raise ValueError('target_approval does not match the registered target')
    origin = target.get('origin')
    if not isinstance(origin, dict) or set(origin) != {'draft_id', 'draft_revision', 'observation_version'}:
        raise ValueError('target approval origin is invalid')
    if not isinstance(target.get('pins'), list) or any(not _valid_pin(pin) for pin in target['pins']):
        raise ValueError('target approval pins are invalid')
    target_json = json.dumps(target, ensure_ascii=False)
    with store.write() as connection:
        binding = get_session(connection, session_id)
        if binding is None:
            raise KeyError(f'unknown session {session_id}')
        if binding.closed:
            raise Conflict('session is closed')
        row = connection.execute(
            'SELECT session_id, current_request_id, target_approval_id FROM guide_plans WHERE plan_id = ?',
            (plan_id,),
        ).fetchone()
        if row is not None:
            if (row['session_id'], row['current_request_id'], row['target_approval_id']) != (
                session_id, current_request_id, target_approval_id
            ):
                raise Conflict('guide plan already installed with other parameters')
            connection.execute(
                'UPDATE guide_plans SET target_snapshot = ? WHERE plan_id = ?',
                (target_json, plan_id),
            )
        else:
            connection.execute('''
                INSERT INTO guide_plans
                    (plan_id, session_id, current_request_id, target_approval_id, target_snapshot)
                VALUES (?, ?, ?, ?, ?)
            ''', (plan_id, session_id, current_request_id, target_approval_id, target_json))
        for slip in slips:
            _upsert_slip(connection, plan_id, slip)
    return get_plan_progress(store, plan_id)


def _upsert_slip(connection, plan_id, slip):
    if not isinstance(slip, dict):
        raise ValueError('each guide slip must be an object')
    slip_plan = _require_id(slip.get('plan_id'))
    issue_request_id = _require_id(slip.get('request_id'))
    slip_id = _require_id(slip.get('slip_id'))
    point = slip.get('point')
    pin = slip.get('pin')
    if slip_plan != plan_id:
        raise ValueError('slip plan_id does not match the installing plan')
    if not isinstance(point, dict) or not isinstance(point.get('point_id'), str):
        raise ValueError('slip point must be the approved provenance point record')
    _require_id(point.get('observation_version'))
    if not _valid_pin(pin):
        raise ValueError('slip pin must be a non-negative integer pair')
    point_json = json.dumps(point, ensure_ascii=False)
    pin_json = json.dumps(pin)
    existing = connection.execute(
        'SELECT plan_id, issue_request_id, point_record, pin FROM guide_slips WHERE slip_id = ?',
        (slip_id,),
    ).fetchone()
    if existing is not None:
        if (existing['plan_id'], existing['issue_request_id'], existing['point_record'], existing['pin']) != (
            plan_id, issue_request_id, point_json, pin_json
        ):
            raise Conflict('guide slip already installed with other parameters')
        return
    issue_owner = connection.execute(
        'SELECT slip_id FROM guide_slips WHERE issue_request_id = ?', (issue_request_id,)
    ).fetchone()
    if issue_owner is not None:
        raise Conflict('issuance request already bound to another slip')
    connection.execute('''
        INSERT INTO guide_slips (slip_id, plan_id, issue_request_id, point_record, pin)
        VALUES (?, ?, ?, ?, ?)
    ''', (slip_id, plan_id, issue_request_id, point_json, pin_json))


def return_slip(store, body):
    plan_id = _require_id(body.get('plan_id'))
    return_request_id = _require_id(body.get('request_id'))
    slip_id = _require_id(body.get('slip_id'))
    receipt = {'plan_id': plan_id, 'request_id': return_request_id, 'slip_id': slip_id}
    with store.write() as connection:
        plan = _get_plan_row(connection, plan_id)
        binding = get_session(connection, plan['session_id'])
        if binding is None:
            raise KeyError(f'unknown session {plan["session_id"]}')
        if binding.closed:
            raise Conflict('session is closed')
        existing = connection.execute(
            'SELECT receipt FROM guide_returns WHERE return_request_id = ?', (return_request_id,)
        ).fetchone()
        if existing is not None:
            stored = json.loads(existing['receipt'])
            if stored != receipt:
                raise Conflict('return request already has other parameters')
            return receipt
        slip = connection.execute(
            'SELECT plan_id FROM guide_slips WHERE slip_id = ?', (slip_id,)
        ).fetchone()
        if slip is None:
            raise KeyError(f'unknown guide slip {slip_id}')
        if slip['plan_id'] != plan_id:
            raise Conflict('guide slip belongs to another plan')
        duplicate = connection.execute(
            'SELECT return_request_id FROM guide_returns WHERE slip_id = ?', (slip_id,)
        ).fetchone()
        if duplicate is not None:
            raise Conflict('slip was already received under another return request')
        connection.execute('''
            INSERT INTO guide_returns (return_request_id, plan_id, slip_id, receipt)
            VALUES (?, ?, ?, ?)
        ''', (return_request_id, plan_id, slip_id, json.dumps(receipt, ensure_ascii=False)))
        return receipt


def swap_plan(store, body):
    plan_id = _require_id(body.get('plan_id'))
    swap_request_id = _require_id(body.get('request_id'))
    with store.write() as connection:
        plan = _get_plan_row(connection, plan_id)
        existing_swap = connection.execute(
            'SELECT plan_id, result FROM guide_swaps WHERE swap_request_id = ?', (swap_request_id,)
        ).fetchone()
        if existing_swap is not None:
            if existing_swap['plan_id'] != plan_id:
                raise Conflict('swap request belongs to another plan')
            return 200, json.loads(existing_swap['result'])
        established = connection.execute(
            'SELECT swap_request_id FROM guide_swaps WHERE plan_id = ?', (plan_id,)
        ).fetchone()
        if established is not None:
            raise Conflict('plan already performed its whole-chart swap under another request id')
        binding = get_session(connection, plan['session_id'])
        if binding is None:
            raise KeyError(f'unknown session {plan["session_id"]}')
        if binding.closed:
            raise Conflict('session is closed')
        occupied = connection.execute(
            'SELECT 1 FROM activations WHERE request_id = ?', (swap_request_id,)
        ).fetchone()
        if occupied is not None:
            raise Conflict('swap request id already belongs to an existing display receipt')
        target = json.loads(plan['target_snapshot'])
        target_pins = _target_star_pins(target)
        slips = connection.execute(
            'SELECT slip_id, point_record, pin FROM guide_slips WHERE plan_id = ? ORDER BY rowid',
            (plan_id,),
        ).fetchall()
        blocking = []
        for slip in slips:
            point = json.loads(slip['point_record'])
            original_pin = tuple(json.loads(slip['pin']))
            star_key = (point.get('observation_version'), point.get('point_id'))
            # A marker or a different star sharing the pin never satisfies the slip.
            if target_pins.get(star_key) != original_pin:
                blocking.append(slip)
        missing = []
        for slip in blocking:
            returned = connection.execute(
                'SELECT 1 FROM guide_returns WHERE slip_id = ?', (slip['slip_id'],)
            ).fetchone()
            if returned is None:
                missing.append(slip['slip_id'])
        if missing:
            return 202, {'status': 'pending', 'request_id': swap_request_id}
        if blocking:
            blocking_ids = [slip['slip_id'] for slip in blocking]
            placeholders = ','.join('?' for _ in blocking_ids)
            return_rows = connection.execute(
                f'SELECT receipt FROM guide_returns '
                f'WHERE plan_id = ? AND slip_id IN ({placeholders}) ORDER BY rowid',
                (plan_id, *blocking_ids),
            ).fetchall()
            returns = [json.loads(row['receipt']) for row in return_rows]
        else:
            returns = []
        receipt = activate_on_connection(
            connection,
            request_id=swap_request_id,
            station_id=binding.station_id,
            session_id=plan['session_id'],
            approval_id=plan['target_approval_id'],
            origin=target['origin'],
            base_pins=target['pins'],
        )
        result = {'receipt': receipt.to_record(), 'returns': returns}
        encoded = json.dumps(result, ensure_ascii=False)
        connection.execute('''
            INSERT INTO guide_swaps (swap_request_id, plan_id, result)
            VALUES (?, ?, ?)
        ''', (swap_request_id, plan_id, encoded))
        connection.execute(
            'UPDATE guide_plans SET swap_request_id = ?, swap_result = ? WHERE plan_id = ?',
            (swap_request_id, encoded, plan_id),
        )
        return 200, result


def get_plan_progress(store, plan_id):
    with store.read() as connection:
        row = _get_plan_row(connection, plan_id)
        swap = json.loads(row['swap_result']) if row['swap_result'] else None
        return {
            'plan_id': row['plan_id'],
            'session_id': row['session_id'],
            'current_request_id': row['current_request_id'],
            'target_approval_id': row['target_approval_id'],
            'installed': True,
            'swap': swap,
        }


def get_return_receipt(store, return_request_id):
    with store.read() as connection:
        row = connection.execute(
            'SELECT receipt FROM guide_returns WHERE return_request_id = ?', (return_request_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f'unknown guide return {return_request_id}')
    return json.loads(row['receipt'])


def get_swap_result(store, swap_request_id):
    with store.read() as connection:
        row = connection.execute(
            'SELECT result FROM guide_swaps WHERE swap_request_id = ?', (swap_request_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f'unknown guide swap {swap_request_id}')
    return json.loads(row['result'])
