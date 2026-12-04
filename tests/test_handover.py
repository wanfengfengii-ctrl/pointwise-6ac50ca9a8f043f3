from tests.support import P1, P2, P3, TheatreTest, emit_scenario, order


class HandoverTests(TheatreTest):
    def setUp(self):
        super().setUp()
        self.site.open()
        self.site.prepare('one', ['a'], 'one-ok')
        self.site.prepare('two', ['b'], 'two-ok')

    def test_pending_before_delivery_keeps_session_open(self):
        request = order('queued', 'one-ok')
        closing = {'session_id': 'lecture', 'handover_id': 'shift'}
        with self.site.boundary('queued', 'before') as gate:
            response = self.site.submit('/changes', request)
            gate.wait()
            pending = self.expect_status(202, '/sessions/close', closing)
            self.assertEqual(pending, {'status': 'pending', 'session_id': 'lecture', 'unresolved': ['queued']})
            self.expect_status(404, '/handovers/shift')
            self.assertEqual(self.site.mark('pointer', [P3])['pins'], [P3])
            gate.proceed.set()
            status, receipt = response.result(timeout=20)
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt['pins'], [P1, P3])
        self.assertEqual(self.site.close()['receipts'], [receipt])

    def test_committed_unverified_keeps_session_open(self):
        request = order('unverified', 'one-ok')
        with self.site.boundary('unverified', 'after', drop=True) as gate:
            gate.proceed.set()
            self.expect_status(202, '/changes', request)
            gate.wait()
        self.assertEqual(self.site.ok('/stations/desk')['sequence'], 1)
        pending = self.expect_status(202, '/sessions/close', {'session_id': 'lecture', 'handover_id': 'shift'})
        self.assertEqual(pending['unresolved'], ['unverified'])
        self.expect_status(404, '/handovers/shift')
        self.assertEqual(self.site.mark('still-open', [P3])['pins'], [P1, P3])
        receipt = self.site.ok('/changes/unverified')
        self.assertEqual(receipt, gate.receipt)
        self.assertEqual(self.site.close()['receipts'], [receipt])

    def test_closed_and_replayed_after_reopen(self):
        first = self.site.ok('/changes', order('first', 'one-ok'))
        second = self.site.ok('/changes', order('second', 'two-ok'))
        handover = self.site.close()
        self.assertEqual(handover, {
            'station_id': 'desk', 'session_id': 'lecture', 'handover_id': 'shift', 'receipts': [first, second],
        })
        self.site.restart()
        self.assertEqual(self.site.ok('/handovers/shift'), handover)
        self.assertEqual(self.site.close(), handover)
        self.expect_status(409, '/sessions/close', {'session_id': 'lecture', 'handover_id': 'other'})
        self.expect_status(409, '/markers', {'station_id': 'desk', 'marker_id': 'pointer', 'pins': [P3]})
        self.expect_status(409, '/changes', order('new', 'one-ok'))
        self.expect_status(404, '/changes/new')
        self.assertEqual(self.site.ok('/changes', order('first', 'one-ok')), first)
        self.assertEqual(self.site.ok('/stations/desk')['pins'], [P2])

    def test_seals_in_actual_sequence_instead_of_confirmation_order(self):
        with self.site.boundary('first', 'after', drop=True) as gate:
            gate.proceed.set()
            self.expect_status(202, '/changes', order('first', 'one-ok'))
            gate.wait()
        second = self.site.ok('/changes', order('second', 'two-ok'))
        first = self.site.ok('/changes/first')
        self.assertEqual(first, gate.receipt)
        self.assertEqual((first['sequence'], second['sequence']), (1, 2))
        self.assertEqual((first['origin']['draft_id'], second['origin']['draft_id']), ('one', 'two'))
        sealed = self.site.close()
        self.assertEqual(sealed['receipts'], [first, second])
        self.site.restart()
        actual = self.site.ok('/handovers/shift')
        self.assertEqual(actual, sealed)
        emit_scenario(
            'closed.sequence_order', input_record={'activation': ['first', 'second'], 'confirmation': ['second', 'first']},
            expected=[1, 2], actual=[first['sequence'], second['sequence']],
            downstream_expected=['first', 'second'], downstream_actual=[entry['request_id'] for entry in actual['receipts']],
            code_paths=['release/lookup.py', 'session/coordination.py', 'session/closing.py', 'board/activation.py'],
            oracle='台端第 1、2 次实显应按执行先后封存，回包和查单结清的先后不会改序。',
        )

    def test_next_session_preserves_history_and_resets_surface(self):
        self.site.mark('pointer', [P3])
        receipt = self.site.ok('/changes', order('previous', 'one-ok'))
        previous_handover = self.site.close()
        self.site.open('next')
        self.assertEqual(self.site.ok('/stations/desk'), {
            'station_id': 'desk', 'session_id': 'next', 'sequence': 1, 'approval_id': None, 'pins': [],
        })
        self.expect_status(409, '/sessions/close', {'session_id': 'next', 'handover_id': 'shift'})
        new_receipt = self.site.ok('/changes', order('today', 'two-ok'))
        self.assertEqual((new_receipt['sequence'], new_receipt['session_id'], new_receipt['pins']), (2, 'next', [P2]))
        self.assertEqual(self.site.ok('/changes', order('previous', 'one-ok')), receipt)
        self.assertEqual(self.site.ok('/handovers/shift'), previous_handover)
        self.assertEqual(self.site.close('next-shift', 'next')['receipts'], [new_receipt])
