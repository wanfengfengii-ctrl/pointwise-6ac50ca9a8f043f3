"""Release (desk-service) side of a registered whole-chart replacement.

The release service owns the fixed registration record, the issued original
slips and the reconciled field swap first receipt.  It never mutates the
table surface directly: installation and swap facts are established at the
touch table and verified back here through reconcile.
"""
import json
import uuid
from dataclasses import dataclass

from board.http import PeerResponseError, PeerUnavailable, identifier, resource_path
from board.composition import normalize_pins
from release.approval import get_approval
from release.deliveries import get_delivery, list_unresolved
from release.lookup import _valid_surface
from session.stations import Conflict, StationGrid
from urllib.parse import unquote


@dataclass(frozen=True)
class GuidePlan:
    plan_id: str
    session_id: str
    current_request_id: str
    target_approval_id: str
    install_confirmed: bool
    reconciled_swap: dict | None

    def record(self):
        return {
            'plan_id': self.plan_id,
            'session_id': self.session_id,
            'current_request_id': self.current_request_id,
            'target_approval_id': self.target_approval_id,
        }


def _get_plan(connection, plan_id):
    row = connection.execute(
        'SELECT plan_id, session_id, current_request_id, target_approval_id, '
        'install_confirmed, reconciled_swap FROM guide_plans WHERE plan_id = ?',
        (plan_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f'unknown guide plan {plan_id}')
    return GuidePlan(
        row['plan_id'], row['session_id'], row['current_request_id'], row['target_approval_id'],
        bool(row['install_confirmed']),
        json.loads(row['reconciled_swap']) if row['reconciled_swap'] else None,
    )


def _slip_record(row):
    return {
        'plan_id': row['plan_id'],
        'request_id': row['issue_request_id'],
        'slip_id': row['slip_id'],
        'point': json.loads(row['point_record']),
        'pin': json.loads(row['pin']),
    }


def _point_in_approval(approval, point_id):
    """Return (frozen point record, pin list) for the point id in approval provenance."""
    for source in approval.sources:
        for point in source['points']:
            if point.get('point_id') == point_id:
                return point, list(source['pin'])
    return None


def _star_pin(approval, observation_version, point_id):
    for source in approval.sources:
        for point in source['points']:
            if point.get('observation_version') == observation_version and point.get('point_id') == point_id:
                return tuple(source['pin'])
    return None


def parse_plan_action(path):
    prefix = '/guide-plans/'
    if not path.startswith(prefix):
        return None
    parts = path[len(prefix):].split('/')
    if len(parts) != 2 or parts[1] not in {'install', 'reconcile'}:
        return None
    return identifier(unquote(parts[0], errors='strict'), limit=160), parts[1]


def register_plan(store, board, body):
    plan_id = identifier(body.get('plan_id'))
    session_id = identifier(body.get('session_id'))
    current_request_id = identifier(body.get('current_request_id'))
    target_approval_id = identifier(body.get('target_approval_id'))
    registration = {
        'plan_id': plan_id,
        'session_id': session_id,
        'current_request_id': current_request_id,
        'target_approval_id': target_approval_id,
    }
    with store.write() as connection:
        existing = connection.execute(
            'SELECT session_id, current_request_id, target_approval_id FROM guide_plans WHERE plan_id = ?',
            (plan_id,),
        ).fetchone()
        if existing is not None:
            if (existing['session_id'], existing['current_request_id'], existing['target_approval_id']) != (
                session_id, current_request_id, target_approval_id
            ):
                raise Conflict('guide plan id already registered with other parameters')
            return registration
        other = connection.execute(
            'SELECT plan_id FROM guide_plans WHERE session_id = ?', (session_id,)
        ).fetchone()
        if other is not None:
            raise Conflict('session already has a registered whole-chart replacement plan')
        delivery = get_delivery(connection, current_request_id)
        if delivery is None:
            raise KeyError(f'unknown current display request {current_request_id}')
        if delivery.request.session_id != session_id:
            raise Conflict('current_request_id belongs to another session')
        closing = connection.execute(
            'SELECT handover_id FROM close_intents WHERE session_id = ?', (session_id,)
        ).fetchone()
        if closing is not None:
            raise Conflict('session is closing or closed')
        unresolved = list_unresolved(connection, session_id)
        if unresolved:
            return 202, {'status': 'pending', 'session_id': session_id, 'unresolved': unresolved}
        target = get_approval(connection, target_approval_id)
        current_approval = get_approval(connection, delivery.request.approval_id)
        binding = board.request('GET', resource_path('/internal/sessions', session_id))
        if binding.get('status') != 'open':
            raise Conflict('session is closed')
        if binding.get('station_id') != delivery.request.station_id:
            raise Conflict('session and current display request refer to different stations')
        grid = StationGrid(binding['rows'], binding['columns'])
        normalize_pins(target.pins, grid)
        surface = board.request('GET', resource_path('/internal/stations', delivery.request.station_id))
        if surface.get('session_id') != session_id:
            raise Conflict('station surface belongs to another session')
        if surface.get('approval_id') != current_approval.approval_id:
            raise Conflict('A is no longer the approval currently effective on the table')
        connection.execute('''
            INSERT INTO guide_plans
                (plan_id, session_id, current_request_id, target_approval_id, install_confirmed)
            VALUES (?, ?, ?, ?, 0)
        ''', (plan_id, session_id, current_request_id, target_approval_id))
    return registration


def issue_slip(store, body):
    plan_id = identifier(body.get('plan_id'))
    issue_request_id = identifier(body.get('request_id'))
    point_id = identifier(body.get('point_id'))
    with store.write() as connection:
        existing = connection.execute(
            'SELECT * FROM guide_slips WHERE issue_request_id = ?', (issue_request_id,)
        ).fetchone()
        if existing is not None:
            if existing['plan_id'] != plan_id or existing['point_id'] != point_id:
                raise Conflict('guide slip issuance request already has other parameters')
            return _slip_record(existing)
        plan = _get_plan(connection, plan_id)
        closing = connection.execute(
            'SELECT 1 FROM close_intents WHERE session_id = ?', (plan.session_id,)
        ).fetchone()
        if closing is not None:
            raise Conflict('session is closing or closed')
        if plan.reconciled_swap is not None:
            # After the verified B swap, new slips are issued against B provenance only.
            basis = get_approval(connection, plan.target_approval_id)
            found = _point_in_approval(basis, point_id)
            if found is None:
                raise Conflict('point has no provenance in the reconciled target chart')
            point_record, pin = found
        else:
            current_delivery = get_delivery(connection, plan.current_request_id)
            if current_delivery is None:
                raise KeyError(f'unknown current display request {plan.current_request_id}')
            chart_a = get_approval(connection, current_delivery.request.approval_id)
            chart_b = get_approval(connection, plan.target_approval_id)
            found_a = _point_in_approval(chart_a, point_id)
            if found_a is None:
                # B-unique stars may only be first-signed after reconcile of B's swap.
                return 202, {'status': 'pending', 'request_id': issue_request_id}
            point_record, pin = found_a
            star_pin_b = _star_pin(chart_b, point_record['observation_version'], point_record['point_id'])
            is_conflict = star_pin_b != tuple(pin)
            if is_conflict and plan.install_confirmed:
                # Post-install affected first signings may be deferred until the swap settles.
                return 202, {'status': 'pending', 'request_id': issue_request_id}
            basis = chart_a
        slip_id = 'slip-' + uuid.uuid4().hex
        connection.execute('''
            INSERT INTO guide_slips
                (issue_request_id, plan_id, slip_id, point_id, point_record, pin, basis_approval_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (
            issue_request_id, plan_id, slip_id, point_id,
            json.dumps(point_record, ensure_ascii=False), json.dumps(pin), basis.approval_id,
        ))
        return {
            'plan_id': plan_id,
            'request_id': issue_request_id,
            'slip_id': slip_id,
            'point': point_record,
            'pin': list(pin),
        }


def get_slip(store, request_id):
    with store.read() as connection:
        row = connection.execute(
            'SELECT * FROM guide_slips WHERE issue_request_id = ?', (request_id,)
        ).fetchone()
    if row is None:
        raise KeyError(f'unknown guide slip request {request_id}')
    return _slip_record(row)


def list_plan_slips(store, plan_id):
    with store.read() as connection:
        _get_plan(connection, plan_id)
        rows = connection.execute(
            'SELECT * FROM guide_slips WHERE plan_id = ? ORDER BY rowid', (plan_id,)
        ).fetchall()
        return [_slip_record(row) for row in rows]


def install_plan(store, board, plan_id):
    with store.read() as connection:
        plan = _get_plan(connection, plan_id)
        if plan.install_confirmed:
            return {'plan_id': plan_id, 'installed': True}
        slips = [_slip_record(row) for row in connection.execute(
            'SELECT * FROM guide_slips WHERE plan_id = ? ORDER BY rowid', (plan_id,)
        ).fetchall()]
        target = get_approval(connection, plan.target_approval_id)
        target_record = {**target.to_record(), 'origin': target.origin()}
        payload = {'plan': plan.record(), 'target_approval': target_record, 'slips': slips}
    board.request('POST', '/internal/guide-install', payload)
    with store.write() as connection:
        connection.execute(
            'UPDATE guide_plans SET install_confirmed = 1 WHERE plan_id = ?', (plan_id,)
        )
    return {'plan_id': plan_id, 'installed': True}


def reconcile_plan(store, board, plan_id):
    with store.read() as connection:
        plan = _get_plan(connection, plan_id)
        if plan.reconciled_swap is not None:
            return 200, plan.reconciled_swap
        target = get_approval(connection, plan.target_approval_id)
    try:
        progress = board.request('GET', resource_path('/guide-plans', plan_id))
    except PeerUnavailable:
        return 202, {'status': 'pending', 'plan_id': plan_id}
    except PeerResponseError as error:
        if error.status in (404, 503):
            return 202, {'status': 'pending', 'plan_id': plan_id}
        raise
    swap = progress.get('swap') if isinstance(progress, dict) else None
    pending = {'status': 'pending', 'plan_id': plan_id}
    if not isinstance(swap, dict) or not isinstance(swap.get('receipt'), dict) \
            or not isinstance(swap.get('returns'), list):
        return 202, pending
    receipt = swap['receipt']
    if (progress.get('plan_id'), progress.get('session_id'),
            progress.get('current_request_id'), progress.get('target_approval_id')) != (
        plan.plan_id, plan.session_id, plan.current_request_id, plan.target_approval_id
    ):
        raise Conflict('board plan progress does not match the registered plan')
    if receipt.get('session_id') != plan.session_id or receipt.get('approval_id') != plan.target_approval_id:
        return 202, pending
    sequence = receipt.get('sequence')
    if receipt.get('origin') != target.origin() or type(sequence) is not int or sequence < 1:
        return 202, pending
    if not _valid_surface(receipt.get('pins')):
        return 202, pending
    for returned in swap['returns']:
        if not isinstance(returned, dict) or returned.get('plan_id') != plan_id \
                or not all(isinstance(returned.get(field), str) for field in ('request_id', 'slip_id')):
            return 202, pending
    encoded = json.dumps(swap, ensure_ascii=False)
    with store.write() as connection:
        row = connection.execute(
            'SELECT reconciled_swap FROM guide_plans WHERE plan_id = ?', (plan_id,)
        ).fetchone()
        if row['reconciled_swap'] is not None:
            return 200, json.loads(row['reconciled_swap'])
        connection.execute(
            'UPDATE guide_plans SET reconciled_swap = ? WHERE plan_id = ?', (encoded, plan_id)
        )
    return 200, swap


def get_plan_progress(store, plan_id):
    with store.read() as connection:
        plan = _get_plan(connection, plan_id)
        return {
            **plan.record(),
            'installed': plan.install_confirmed,
            'swap': plan.reconciled_swap,
        }
