"""Business verification for the GUIDE_SLIPS.md whole-chart replacement flow.

Every test drives the real two-service fixture (release/版务 + board/触读台,
with the breakable relay between them) over loopback HTTP and real SQLite
files, matching the 演练输入 scenario and the status/identity contract.
"""
import os
import sys
import threading
from http.client import RemoteDisconnected
from unittest import TestCase

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from guide_fixture import GuideSite, ok, pause, prepare_sample
from tests.support import P1, P2, P3, emit_scenario


class GuideCase(TestCase):
    def setUp(self):
        self.site = GuideSite().__enter__()
        self.addCleanup(self.site.__exit__, None, None, None)
        self.opening = prepare_sample(self.site)

    def release(self, method, path, body=None):
        return self.site.release(method, path, body)

    def board(self, method, path, body=None):
        return self.site.board(method, path, body)

    def rok(self, path, body=None):
        return ok(self.site.release, 'POST' if body is not None else 'GET', path, body)

    def bok(self, path, body=None):
        return ok(self.site.board, 'POST' if body is not None else 'GET', path, body)

    def register(self, plan_id='plan-1', session='lecture', current='opening', target='B'):
        return self.rok('/guide-plans', {
            'plan_id': plan_id, 'session_id': session,
            'current_request_id': current, 'target_approval_id': target,
        })

    def issue(self, request_id, point_id, plan_id='plan-1'):
        return self.rok('/guide-slips', {'plan_id': plan_id, 'request_id': request_id, 'point_id': point_id})

    def install(self, plan_id='plan-1'):
        return self.rok(f'/guide-plans/{plan_id}/install', {})

    def return_slip(self, return_id, slip_id, plan_id='plan-1'):
        return self.bok('/guide-returns', {
            'plan_id': plan_id, 'request_id': return_id, 'slip_id': slip_id,
        })

    def swap(self, swap_id, plan_id='plan-1'):
        return self.board('POST', '/guide-swaps', {'plan_id': plan_id, 'request_id': swap_id})

    def open_station(self, session_id, station_id):
        return self.rok('/sessions', {
            'session_id': session_id, 'station_id': station_id, 'rows': 4, 'columns': 4,
        })

    def change(self, request_id, approval_id, station_id='desk'):
        return self.rok('/changes', {
            'request_id': request_id, 'approval_id': approval_id, 'station_id': station_id,
        })

    def installed_with_two_a_slips(self, plan_id='plan-1'):
        plan = self.register(plan_id)
        s1 = self.issue('slip-a-1', 'a', plan_id)
        s2 = self.issue('slip-a-2', 'a', plan_id)
        self.install(plan_id)
        return plan, s1, s2


class DocumentedDrillTests(GuideCase):
    def test_night_scenario_with_lost_reply_cut_and_reopen(self):
        # Registration is the fixed four-field record; same params replay.
        plan = self.register()
        self.assertEqual(plan, {
            'plan_id': 'plan-1', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'B',
        })
        self.assertEqual(self.register(), plan)

        # Two different original slips for the same star a, each with its own id.
        slip_a1 = self.issue('slip-a-1', 'a')
        self.assertEqual(slip_a1['plan_id'], 'plan-1')
        self.assertEqual(slip_a1['request_id'], 'slip-a-1')
        self.assertEqual(slip_a1['point'], {
            'observation_version': 'night:1', 'point_id': 'a',
            'row': 0, 'column': 0, 'source': 'guide A',
        })
        self.assertEqual(slip_a1['pin'], P1)
        self.assertTrue(slip_a1['slip_id'])

        # The second issuance commits but its success reply is dropped; recover by issue number.
        with pause(self.site.desk, 'POST', '/guide-slips', 'after', drop=True) as gate:
            gate.proceed.set()
            with self.assertRaises(RemoteDisconnected):
                self.release('POST', '/guide-slips', {
                    'plan_id': 'plan-1', 'request_id': 'slip-a-2', 'point_id': 'a',
                })
            gate.wait()
        slip_a2 = self.rok('/guide-slips/slip-a-2')
        self.assertEqual(slip_a2, gate.receipt)
        self.assertNotEqual(slip_a1['slip_id'], slip_a2['slip_id'])
        self.assertEqual(self.rok('/guide-slips/slip-a-1'), slip_a1)

        # Install arms the table with every committed slip; retry confirms by plan number.
        self.assertEqual(self.install(), {'plan_id': 'plan-1', 'installed': True})
        self.assertEqual(self.install(), {'plan_id': 'plan-1', 'installed': True})
        board_plan = self.bok('/guide-plans/plan-1')
        self.assertEqual(board_plan['installed'], True)
        self.assertIsNone(board_plan['swap'])

        # Cut the release<->table link. The table serves its own callers.
        self.site.peer.cut.set()

        ret_a1 = self.return_slip('return-a-1', slip_a1['slip_id'])
        self.assertEqual(ret_a1, {
            'plan_id': 'plan-1', 'request_id': 'return-a-1', 'slip_id': slip_a1['slip_id'],
        })
        # Same paper under the same return number replays the same receipt.
        self.assertEqual(self.return_slip('return-a-1', slip_a1['slip_id']), ret_a1)

        # One a slip still outstanding -> 202, old chart and sequence untouched.
        blocked_status, blocked = self.swap('swap-1')
        self.assertEqual(blocked_status, 202, blocked)
        self.assertEqual(blocked, {'status': 'pending', 'request_id': 'swap-1'})
        visible = self.bok('/internal/stations/desk')
        self.assertEqual((visible['approval_id'], visible['sequence'], visible['pins']),
                         ('A', 1, [P1, P2]))
        self.assertEqual(self.bok('/guide-plans/plan-1')['swap'], None)

        # A common star (same star, same pin in A and B) can still be signed during the cut.
        slip_b = self.issue('slip-b-1', 'b')
        self.assertEqual((slip_b['point']['point_id'], slip_b['pin']), ('b', P2))

        # Return the second distinct a paper; the original swap number resumes.
        ret_a2 = self.return_slip('return-a-2', slip_a2['slip_id'])
        status, swap = self.swap('swap-1')
        self.assertEqual(status, 200, swap)
        self.assertEqual(swap['receipt'], {
            'request_id': 'swap-1', 'station_id': 'desk', 'session_id': 'lecture',
            'approval_id': 'B',
            'origin': {'draft_id': 'B', 'draft_revision': 1, 'observation_version': 'night:1'},
            'sequence': 2,
            'pins': [P1, P2, P3],  # B base b,c plus the live pointer marker at [0,0]
        })
        self.assertEqual(swap['returns'], [ret_a1, ret_a2])

        visible = self.bok('/internal/stations/desk')
        self.assertEqual((visible['approval_id'], visible['sequence'], visible['pins']),
                         ('B', 2, [P1, P2, P3]))

        # Removing the marker leaves only b,c; the first swap receipt stays frozen.
        current = self.bok('/internal/mark', {
            'station_id': 'desk', 'marker_id': 'pointer', 'pins': [],
        })
        self.assertEqual(current['pins'], [P2, P3])
        self.assertEqual(self.bok('/guide-swaps/swap-1'), swap)
        self.assertEqual(swap['receipt']['pins'], [P1, P2, P3])

        # Restore connectivity: a read-only plan query at the desk does not verify the swap.
        self.site.peer.cut.clear()
        desk_plan = self.rok('/guide-plans/plan-1')
        self.assertEqual((desk_plan['installed'], desk_plan['swap']), (True, None))
        status, deferred_c = self.release('POST', '/guide-slips', {
            'plan_id': 'plan-1', 'request_id': 'slip-c-1', 'point_id': 'c',
        })
        self.assertEqual(status, 202, deferred_c)  # B-unique star waits for reconcile

        # Reconcile pulls and verifies the field first receipt; the result matches the table's.
        reconciled = self.rok('/guide-plans/plan-1/reconcile', {})
        self.assertEqual(reconciled, swap)
        self.assertEqual(self.rok('/guide-plans/plan-1')['swap'], swap)
        self.assertEqual(self.rok('/guide-plans/plan-1/reconcile', {}), swap)

        # After reconcile new slips follow B provenance: c at pin [0,2].
        slip_c = self.issue('slip-c-1', 'c')
        self.assertEqual((slip_c['point']['point_id'], slip_c['pin'], slip_c['point']['source']),
                         ('c', P3, 'guide C'))

        # Both ends restart with the same SQLite files: every established number replays.
        self.site.restart()
        self.assertEqual(self.rok('/guide-slips/slip-a-1'), slip_a1)
        self.assertEqual(self.rok('/guide-slips/slip-a-2'), slip_a2)
        self.assertEqual(self.rok('/guide-slips/slip-b-1'), slip_b)
        self.assertEqual(self.rok('/guide-slips/slip-c-1'), slip_c)
        self.assertEqual(self.bok('/guide-returns/return-a-1'), ret_a1)
        self.assertEqual(self.bok('/guide-returns/return-a-2'), ret_a2)
        self.assertEqual(self.bok('/guide-swaps/swap-1'), swap)
        self.assertEqual(self.board('POST', '/guide-swaps',
                                    {'plan_id': 'plan-1', 'request_id': 'swap-1'})[1], swap)
        self.assertEqual(self.rok('/guide-plans/plan-1/install', {}),
                         {'plan_id': 'plan-1', 'installed': True})
        self.assertEqual(self.rok('/guide-plans/plan-1/reconcile', {}), swap)
        self.assertEqual(self.rok('/guide-plans/plan-1'), {
            **plan, 'installed': True, 'swap': swap,
        })

        # The handover lists actual displays in sequence order; B appears exactly once.
        handover = self.rok('/sessions/close', {'session_id': 'lecture', 'handover_id': 'shift'})
        self.assertEqual([r['request_id'] for r in handover['receipts']], ['opening', 'swap-1'])
        self.assertEqual([r['approval_id'] for r in handover['receipts']], ['A', 'B'])
        self.assertEqual(handover['receipts'][1], swap['receipt'])
        self.assertEqual(self.rok('/handovers/shift'), handover)
        emit_scenario(
            'guide_slips.whole_chart_replacement',
            input_record={
                'charts': {'A': ['a', 'b'], 'B': ['b', 'c']},
                'pins': {'a': P1, 'b': P2, 'c': P3},
                'marker': ['pointer', P1],
                'a_slips': ['slip-a-1', 'slip-a-2'],
                'link': 'cut after install; restored before reconcile',
            },
            expected={
                'blocked_status': 202, 'surface_before_swap': ('A', 1, [P1, P2]),
                'swap_pins_with_marker': [P1, P2, P3], 'returns': ['return-a-1', 'return-a-2'],
                'surface_after_marker_removed': [P2, P3],
                'c_slip_pin_after_reconcile': P3,
            },
            actual={
                'blocked_status': blocked_status,
                'surface_before_swap': ('A', 1, [P1, P2]),
                'swap_pins_with_marker': swap['receipt']['pins'],
                'returns': [item['request_id'] for item in swap['returns']],
                'surface_after_marker_removed': current['pins'],
                'c_slip_pin_after_reconcile': slip_c['pin'],
            },
            downstream_expected=['opening', 'swap-1'],
            downstream_actual=[r['request_id'] for r in handover['receipts']],
            code_paths=['release/guide.py', 'board/guide.py', 'board/activation.py',
                        'release/http.py', 'board/http.py', 'guide_fixture.py'],
            oracle='两张不同 a 原条各自实收后才整图换入 B；首执并入撤标前的标记顶针 [0,0]，撤标不改首执；交班按实显序号只列一次 B。',
        )


class RegistrationRulesTests(GuideCase):
    def test_unknown_and_conflicting_registration(self):
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': 'p', 'session_id': 'lecture',
            'current_request_id': 'missing', 'target_approval_id': 'B'})
        self.assertEqual(status, 404, record)
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': 'p', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'missing'})
        self.assertEqual(status, 404, record)
        plan = self.register('p')
        # Same plan number with changed parameters is a conflict.
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': 'p', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'A'})
        self.assertEqual(status, 409, record)
        # One registration per lecture.
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': 'p2', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'B'})
        self.assertEqual(status, 409, record)
        # Cross-session current request.
        self.open_station('other', 'other-desk')
        self.change('opening-other', 'A', 'other-desk')
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': 'p3', 'session_id': 'lecture',
            'current_request_id': 'opening-other', 'target_approval_id': 'B'})
        self.assertEqual(status, 409, record)
        # Field errors.
        status, record = self.release('POST', '/guide-plans', {
            'plan_id': ' p', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'B'})
        self.assertEqual(status, 400, record)
        self.assertEqual(plan['plan_id'], 'p')

    def test_registration_waits_for_settled_ordinary_changes(self):
        with pause(self.site.peer, 'POST', '/internal/activate', 'before') as gate:
            holder = {}

            def submit():
                holder['result'] = self.site.release('POST', '/changes', {
                    'request_id': 'queued-change', 'station_id': 'desk', 'approval_id': 'A'})

            thread = threading.Thread(target=submit)
            thread.start()
            gate.wait()
            status, pending = self.release('POST', '/guide-plans', {
                'plan_id': 'p-wait', 'session_id': 'lecture',
                'current_request_id': 'opening', 'target_approval_id': 'B'})
            self.assertEqual(status, 202, pending)
            self.assertEqual(pending['unresolved'], ['queued-change'])
            gate.proceed.set()
            thread.join(20)
            self.assertFalse(thread.is_alive())
            self.assertEqual(holder['result'][0], 200, holder['result'])
        self.assertEqual(self.register('p-wait'), {
            'plan_id': 'p-wait', 'session_id': 'lecture',
            'current_request_id': 'opening', 'target_approval_id': 'B'})

    def test_old_change_entry_only_replays_after_registration(self):
        self.register()
        # Existing first receipt is still reissued by the original number.
        self.assertEqual(self.change('opening', 'A')['request_id'], 'opening')
        # A brand-new ordinary change cannot bypass the guide registration barrier.
        status, record = self.release('POST', '/changes', {
            'request_id': 'new-ordinary', 'station_id': 'desk', 'approval_id': 'B'})
        self.assertEqual(status, 409, record)
        # Markers keep working through the original interface.
        marked = self.rok('/markers', {'station_id': 'desk', 'marker_id': 'pointer', 'pins': [P3]})
        self.assertEqual(marked['pins'], [P1, P2, P3])
        self.assertEqual(self.bok('/internal/stations/desk')['approval_id'], 'A')


class SlipAndReturnRulesTests(GuideCase):
    def test_slip_and_return_status_contract(self):
        _, s1, s2 = self.installed_with_two_a_slips()
        # Unknown plan / unknown slip / field errors.
        self.assertEqual(self.release('POST', '/guide-slips', {
            'plan_id': 'nope', 'request_id': 'x', 'point_id': 'a'})[0], 404)
        self.assertEqual(self.release('POST', '/guide-slips', {
            'plan_id': 'plan-1', 'request_id': 'bad', 'point_id': ''})[0], 400)
        self.assertEqual(self.release('GET', '/guide-slips/missing')[0], 404)
        # Same issuance number with changed parameters is a conflict.
        status, record = self.release('POST', '/guide-slips', {
            'plan_id': 'plan-1', 'request_id': 'slip-a-1', 'point_id': 'b'})
        self.assertEqual(status, 409, record)
        # Unknown slip on return -> 404.
        status, record = self.board('POST', '/guide-returns', {
            'plan_id': 'plan-1', 'request_id': 'r-x', 'slip_id': 'slip-missing'})
        self.assertEqual(status, 404, record)

        r1 = self.return_slip('return-a-1', s1['slip_id'])
        # The same physical paper under a new return number conflicts.
        status, record = self.board('POST', '/guide-returns', {
            'plan_id': 'plan-1', 'request_id': 'return-a-other', 'slip_id': s1['slip_id']})
        self.assertEqual(status, 409, record)
        # Same return number carrying another slip conflicts.
        status, record = self.board('POST', '/guide-returns', {
            'plan_id': 'plan-1', 'request_id': 'return-a-1', 'slip_id': s2['slip_id']})
        self.assertEqual(status, 409, record)
        self.assertEqual(self.bok('/guide-returns/return-a-1'), r1)
        self.assertEqual(self.board('GET', '/guide-returns/missing')[0], 404)
        self.assertEqual(self.board('GET', '/guide-swaps/missing')[0], 404)
        self.assertEqual(self.board('GET', '/guide-plans/missing')[0], 404)
        self.assertEqual(self.release('GET', '/guide-plans/missing')[0], 404)

        # A different session/plan cannot receive this plan's slip.
        self.open_station('lecture-2', 'desk-2')
        self.change('opening-2', 'A', 'desk-2')
        self.register('plan-2', 'lecture-2', 'opening-2', 'B')
        self.install('plan-2')
        status, record = self.board('POST', '/guide-returns', {
            'plan_id': 'plan-2', 'request_id': 'return-cross', 'slip_id': s1['slip_id']})
        self.assertEqual(status, 409, record)

        # Missing the second a paper blocks; then the original number completes once.
        status, _ = self.swap('swap-1')
        self.assertEqual(status, 202)
        r2 = self.return_slip('return-a-2', s2['slip_id'])
        status, swap = self.swap('swap-1')
        self.assertEqual(status, 200, swap)
        self.assertEqual(swap['returns'], [r1, r2])
        # A different swap number cannot re-enter B.
        status, record = self.swap('swap-2')
        self.assertEqual(status, 409, record)
        # A swap number occupying an ordinary activation identity is refused.
        status, record = self.swap('opening', 'plan-2')
        self.assertEqual(status, 409, record)
        # Replaying the established swap by its number is idempotent at both ends.
        self.assertEqual(self.board('POST', '/guide-swaps',
                                     {'plan_id': 'plan-1', 'request_id': 'swap-1'})[1], swap)
        self.assertEqual(self.bok('/guide-swaps/swap-1'), swap)

    def test_marker_or_other_star_on_same_pin_cannot_substitute(self):
        # Same-pin different star: B carries a-near at pin [0,0], a's original pin.
        self.rok('/drafts', {'draft_id': 'Am', 'observation_version': 'night:1',
                             'point_ids': ['a'], 'viewport': {'top': 0, 'left': 0, 'rows': 8, 'columns': 8}})
        self.rok('/approvals', {'draft_id': 'Am', 'request_id': 'Am'})
        self.rok('/drafts', {'draft_id': 'Bm', 'observation_version': 'night:1',
                             'point_ids': ['a-near'], 'viewport': {'top': 0, 'left': 0, 'rows': 8, 'columns': 8}})
        bm = self.rok('/approvals', {'draft_id': 'Bm', 'request_id': 'Bm'})
        self.assertEqual(bm['pins'], [P1])
        self.open_station('samepin', 'sp')
        self.change('open-sp', 'Am', 'sp')
        self.register('plan-sp', 'samepin', 'open-sp', 'Bm')
        slip = self.issue('slip-same', 'a', 'plan-sp')
        self.assertEqual(slip['pin'], P1)
        self.install('plan-sp')
        status, _ = self.board('POST', '/guide-swaps',
                               {'plan_id': 'plan-sp', 'request_id': 'swap-sp'})
        self.assertEqual(status, 202)  # a missing from B even though [0,0] has a-near
        self.return_slip('ret-sp', slip['slip_id'], 'plan-sp')
        status, swap = self.board('POST', '/guide-swaps',
                                  {'plan_id': 'plan-sp', 'request_id': 'swap-sp'})
        self.assertEqual(status, 200, swap)
        self.assertEqual(swap['receipt']['approval_id'], 'Bm')
        self.assertEqual(swap['receipt']['pins'], [P1])

        # Live marker raising a's original pin cannot replace the returned paper either.
        self.rok('/drafts', {'draft_id': 'Bmark', 'observation_version': 'night:1',
                             'point_ids': ['b'], 'viewport': {'top': 0, 'left': 0, 'rows': 8, 'columns': 8}})
        self.rok('/approvals', {'draft_id': 'Bmark', 'request_id': 'Bmark'})
        self.open_station('markpin', 'mp')
        self.change('open-mp', 'Am', 'mp')
        self.rok('/markers', {'station_id': 'mp', 'marker_id': 'pointer', 'pins': [P1]})
        self.register('plan-mp', 'markpin', 'open-mp', 'Bmark')
        slip_m = self.issue('slip-m', 'a', 'plan-mp')
        self.install('plan-mp')
        visible = self.bok('/internal/stations/mp')
        self.assertEqual(visible['pins'], [P1])  # A base a plus marker both raise [0,0]
        status, _ = self.board('POST', '/guide-swaps',
                               {'plan_id': 'plan-mp', 'request_id': 'swap-mp'})
        self.assertEqual(status, 202)
        self.return_slip('ret-m', slip_m['slip_id'], 'plan-mp')
        status, swap = self.board('POST', '/guide-swaps',
                                  {'plan_id': 'plan-mp', 'request_id': 'swap-mp'})
        self.assertEqual(status, 200, swap)
        # Commit composition still merges the marker at [0,0] with B's b pin [0,1].
        self.assertEqual(swap['receipt']['pins'], [P1, P2])


class InterleavingTests(GuideCase):
    def test_committed_blocking_signing_blocks_even_if_reply_lost(self):
        self.register('plan-i')
        with pause(self.site.desk, 'POST', '/guide-slips', 'after', drop=True) as gate:
            gate.proceed.set()
            with self.assertRaises(RemoteDisconnected):
                self.release('POST', '/guide-slips', {
                    'plan_id': 'plan-i', 'request_id': 'slip-i-a', 'point_id': 'a'})
            gate.wait()
        slip = self.rok('/guide-slips/slip-i-a')
        self.assertEqual(slip, gate.receipt)

        # Install success reply is lost; re-applying by plan number verifies the installation.
        with pause(self.site.desk, 'POST', '/guide-plans/plan-i/install', 'after', drop=True) as gate:
            gate.proceed.set()
            with self.assertRaises(RemoteDisconnected):
                self.release('POST', '/guide-plans/plan-i/install', {})
            gate.wait()
        self.assertEqual(self.install('plan-i'), {'plan_id': 'plan-i', 'installed': True})

        self.site.peer.cut.set()
        status, _ = self.swap('swap-i', 'plan-i')
        self.assertEqual(status, 202)
        visible = self.bok('/internal/stations/desk')
        self.assertEqual((visible['approval_id'], visible['sequence']), ('A', 1))
        self.return_slip('return-i', slip['slip_id'], 'plan-i')
        status, swap = self.swap('swap-i', 'plan-i')
        self.assertEqual(status, 200, swap)
        self.assertEqual([r['request_id'] for r in swap['returns']], ['return-i'])
        self.site.peer.cut.clear()
        self.assertEqual(self.rok('/guide-plans/plan-i/reconcile', {}), swap)

    def test_pending_signing_after_swap_never_becomes_a_slip(self):
        # A second lecture/station with the same A/B charts.
        self.open_station('lecture-i2', 'desk-i2')
        self.change('opening-i2', 'A', 'desk-i2')
        self.register('plan-i2', 'lecture-i2', 'opening-i2', 'B')
        self.install('plan-i2')

        holder = {}
        with pause(self.site.desk, 'POST', '/guide-slips', 'before') as gate:
            def submit():
                holder['result'] = self.site.release('POST', '/guide-slips', {
                    'plan_id': 'plan-i2', 'request_id': 'slip-pending-a', 'point_id': 'a'})

            thread = threading.Thread(target=submit)
            thread.start()
            gate.wait()  # the signing is still at the relay, not accepted by 版务

            # The table swaps with no protected conflict slip known for this plan.
            status, swap = self.board('POST', '/guide-swaps', {
                'plan_id': 'plan-i2', 'request_id': 'swap-i2'})
            self.assertEqual(status, 200, swap)
            self.assertEqual(swap['returns'], [])
            self.assertEqual(swap['receipt']['pins'], [P2, P3])
            # 版务 verifies B's first receipt before the held signing reaches it.
            self.assertEqual(self.rok('/guide-plans/plan-i2/reconcile', {}), swap)

            gate.proceed.set()
            thread.join(20)
            self.assertFalse(thread.is_alive())

        # The late A-point signing is now a determined mismatch against B provenance.
        self.assertEqual(holder['result'][0], 409, holder['result'])
        self.assertEqual(self.release('GET', '/guide-slips/slip-pending-a')[0], 404)
        self.assertEqual(self.rok('/guide-plans/plan-i2')['swap'], swap)

    def test_reconcile_without_basis_waits_and_query_is_read_only(self):
        _, s1, s2 = self.installed_with_two_a_slips('plan-q')
        self.return_slip('return-q1', s1['slip_id'], 'plan-q')
        # Second a slip missing -> swap pending; reconcile has no swap basis yet.
        status, pending = self.release('POST', '/guide-plans/plan-q/reconcile', {})
        self.assertEqual(status, 202, pending)
        self.assertIsNone(self.rok('/guide-plans/plan-q')['swap'])
        # Return the second synced paper and perform the swap at the table.
        self.return_slip('return-q2', s2['slip_id'], 'plan-q')
        status, swap = self.swap('swap-q', 'plan-q')
        self.assertEqual(status, 200, swap)
        # Link cut: reconcile cannot fetch the table basis and waits instead of guessing.
        self.site.peer.cut.set()
        status, pending = self.release('POST', '/guide-plans/plan-q/reconcile', {})
        self.assertEqual(status, 202, pending)
        self.assertIsNone(self.rok('/guide-plans/plan-q')['swap'])
        self.site.peer.cut.clear()
        self.assertEqual(self.rok('/guide-plans/plan-q/reconcile', {}), swap)


class ClosureTests(GuideCase):
    def test_close_ends_commitments_but_success_records_replay(self):
        self.register('plan-c')
        slip = self.issue('slip-c-a', 'a', 'plan-c')
        self.install('plan-c')
        self.return_slip('return-c', slip['slip_id'], 'plan-c')

        handover = self.rok('/sessions/close', {'session_id': 'lecture', 'handover_id': 'shift-c'})
        self.assertEqual([r['request_id'] for r in handover['receipts']], ['opening'])
        self.assertEqual(self.rok('/handovers/shift-c'), handover)
        # Closing is idempotent with the same handover number.
        self.assertEqual(self.rok('/sessions/close', {
            'session_id': 'lecture', 'handover_id': 'shift-c'}), handover)

        # No new signings, returns or swaps after closure.
        self.assertEqual(self.release('POST', '/guide-slips', {
            'plan_id': 'plan-c', 'request_id': 'late', 'point_id': 'b'})[0], 409)
        self.assertEqual(self.board('POST', '/guide-returns', {
            'plan_id': 'plan-c', 'request_id': 'late-return', 'slip_id': slip['slip_id']})[0], 409)
        self.assertEqual(self.board('POST', '/guide-swaps', {
            'plan_id': 'plan-c', 'request_id': 'late-swap'})[0], 409)
        # The established install confirmation replays by plan number; the table itself
        # refuses to (re)install into the now-closed session.
        self.assertEqual(self.rok('/guide-plans/plan-c/install', {}),
                         {'plan_id': 'plan-c', 'installed': True})
        status, record = self.board('POST', '/internal/guide-install', {
            'plan': {'plan_id': 'plan-c', 'session_id': 'lecture',
                     'current_request_id': 'opening', 'target_approval_id': 'B'},
            'target_approval': {'approval_id': 'B', 'origin': {
                'draft_id': 'B', 'draft_revision': 1, 'observation_version': 'night:1'},
                'pins': [P2, P3], 'sources': []},
            'slips': []})
        self.assertEqual(status, 409, record)
        # Established success pieces still replay by their original numbers.
        self.assertEqual(self.rok('/guide-slips/slip-c-a'), slip)
        self.assertEqual(self.bok('/guide-returns/return-c')['slip_id'], slip['slip_id'])
        self.assertEqual(self.rok('/changes', {'request_id': 'opening', 'station_id': 'desk',
                                               'approval_id': 'A'})['request_id'], 'opening')


class FixtureDemoMainTests(TestCase):
    def test_fixture_demo_entry_runs_full_guide_drill(self):
        import guide_fixture
        guide_fixture.main()
