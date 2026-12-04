from tests.support import P1, P2, P3, TheatreTest, emit_scenario, order


class ShowTests(TheatreTest):
    def setUp(self):
        super().setUp()
        self.site.open()

    def test_frozen_approval_after_edit(self):
        approval = self.site.prepare('map', ['b'], 'approved')
        changed = self.site.draft('map', ['c'])
        self.assertEqual(changed['pins'], [P3])
        self.assertEqual(self.site.ok('/approvals/approved'), approval)
        receipt = self.site.ok('/changes', order('show', 'approved'))
        self.assertEqual(receipt, {
            'request_id': 'show', 'approval_id': 'approved', 'station_id': 'desk', 'session_id': 'lecture',
            'origin': {'draft_id': 'map', 'draft_revision': 1, 'observation_version': 'night:1'},
            'sequence': 1, 'pins': [P2],
        })
        self.assertEqual(self.site.ok('/stations/desk')['pins'], [P2])

    def test_approval_replay_and_conflict(self):
        approval = self.site.prepare('map', ['a'], 'original')
        self.site.draft('map', ['b'])
        self.site.draft('other', ['c'])
        self.assertEqual(self.site.approve('map', 'original'), approval)
        self.expect_status(409, '/approvals', {'draft_id': 'other', 'request_id': 'original'})
        self.expect_status(404, '/approvals', {'draft_id': 'missing', 'request_id': 'unused'})
        self.expect_status(404, '/approvals/unused')
        self.assertEqual(self.site.ok('/approvals/original'), approval)

    def test_same_surface_different_origins(self):
        self.site.open('second-lecture', 'second-desk')
        self.site.prepare('old', ['a'], 'old-ok')
        self.site.prepare('only-second', ['b'], 'only-second-ok')
        self.site.prepare('both', ['a', 'b'], 'both-ok')
        for station, approval, expected in (
            ('desk', 'only-second-ok', [P2]), ('second-desk', 'both-ok', [P1, P2]),
        ):
            with self.subTest(station=station):
                self.site.ok('/changes', order(f'{station}-old', 'old-ok', station))
                self.site.mark('pointer', [P1], station)
                receipt = self.site.ok('/changes', order(f'{station}-new', approval, station))
                self.assertEqual(receipt['pins'], [P1, P2])
                self.assertEqual(receipt['sequence'], 2)
                self.assertEqual(receipt['origin']['draft_id'], approval.removesuffix('-ok'))
                self.assertEqual(self.site.mark('pointer', [], station)['pins'], expected)
                self.assertEqual(self.site.ok(f'/changes/{station}-new'), receipt)
                self.assertEqual(self.site.ok(f'/stations/{station}')['pins'], expected)

    def test_marker_at_actual_commit(self):
        self.site.prepare('old', ['a'], 'old-ok')
        self.site.ok('/changes', order('old-show', 'old-ok'))
        self.site.mark('pointer', [P1])
        approval = self.site.prepare('map', ['b'], 'approved')
        self.site.draft('map', ['c'])
        command = order('new-show', 'approved')
        with self.site.boundary('new-show', 'before', drop=False) as gate:
            response = self.site.submit('/changes', command)
            gate.wait()
            self.expect_status(202, '/changes/new-show')
            self.assertEqual(self.site.mark('pointer', [P3])['pins'], [P1, P3])
            self.assertEqual(gate.command['base_pins'], approval['pins'])
            gate.proceed.set()
            status, receipt = response.result(timeout=20)
        self.assertEqual(status, 200, receipt)
        self.assertEqual(receipt['sequence'], 2)
        self.assertEqual(receipt['origin'], {'draft_id': 'map', 'draft_revision': 1, 'observation_version': 'night:1'})
        self.assertEqual(receipt['pins'], [P2, P3])
        current = self.site.mark('pointer', [])
        self.assertEqual(current['pins'], [P2])
        self.assertEqual(self.site.ok('/changes/new-show'), receipt)
        emit_scenario(
            'frozen.marker_before_commit',
            input_record={'base_at_approval': approval['pins'], 'marker_sequence': [[P1], [P3], []], 'request': command},
            expected=[P2, P3], actual=receipt['pins'], downstream_expected=[P2], downstream_actual=current['pins'],
            code_paths=['release/approval.py', 'release/change.py', 'board/activation.py', 'board/markers.py'],
            oracle='换图首执包含批准时固定的第 2 针和提交时标记的第 3 针，撤标只留下第 2 针。',
        )

    def test_empty_base_leaves_marker_effective(self):
        self.site.prepare('base', ['a'], 'base-ok')
        self.site.prepare('empty', [], 'empty-ok')
        self.site.ok('/changes', order('base-show', 'base-ok'))
        self.site.mark('pointer', [P3])
        receipt = self.site.ok('/changes', order('empty-show', 'empty-ok'))
        self.assertEqual(receipt['pins'], [P3])
        self.assertEqual(self.site.mark('pointer', [])['pins'], [])
        self.assertEqual(self.site.ok('/stations/desk')['approval_id'], 'empty-ok')
        self.assertEqual(self.site.ok('/changes/empty-show'), receipt)

    def test_independent_markers(self):
        self.assertEqual(self.site.ok('/stations/desk')['pins'], [])
        self.assertEqual(self.site.mark('one', [P3, P1, P1])['pins'], [P1, P3])
        self.assertEqual(self.site.mark('two', [P1])['pins'], [P1, P3])
        self.assertEqual(self.site.mark('one', [P2])['pins'], [P1, P2])
        self.assertEqual(self.site.mark('one', [])['pins'], [P1])
        self.assertEqual(self.site.mark('two', [])['pins'], [])
        self.site.prepare('map', ['a'], 'approved')
        self.site.ok('/changes', order('show', 'approved'))
        self.site.mark('one', [P1])
        self.site.mark('two', [P1])
        self.assertEqual(self.site.mark('one', [])['pins'], [P1])
        self.assertEqual(self.site.mark('two', [])['pins'], [P1])
        self.assertEqual(self.site.mark('absent', [])['pins'], [P1])

    def test_station_binding(self):
        self.site.mark('marker', [P1])
        saved = self.site.ok('/stations/desk')
        for session in ('lecture', 'rival'):
            self.expect_status(409, '/sessions', {'session_id': session, 'station_id': 'desk', 'rows': 2, 'columns': 2})
        self.expect_status(400, '/sessions', {'session_id': 'illegal', 'station_id': 'extra', 'rows': True, 'columns': 2})
        self.expect_status(404, '/stations/extra')
        self.assertEqual(self.site.ok('/stations/desk'), saved)
        self.site.open('parallel', 'extra', rows=2, columns=3)
        self.assertEqual(self.site.ok('/stations/extra'), {
            'station_id': 'extra', 'session_id': 'parallel', 'sequence': 0, 'approval_id': None, 'pins': [],
        })

    def test_invalid_marker_and_out_of_grid_base(self):
        self.site.open('small', 'mini', rows=1, columns=1)
        before = self.site.mark('marker', [P1], 'mini')
        for invalid in (P2, [0, -1], [True, 0], [0, 0.0], [0]):
            with self.subTest(invalid=invalid):
                self.expect_status(400, '/markers', {'station_id': 'mini', 'marker_id': 'marker', 'pins': [invalid]})
                self.assertEqual(self.site.ok('/stations/mini'), before)
        self.site.prepare('wide', ['b'], 'wide-ok')
        self.expect_status(400, '/changes', order('invalid', 'wide-ok', 'mini'))
        self.expect_status(404, '/changes/invalid')
        self.assertEqual(self.site.ok('/stations/mini'), before)
        self.assertEqual(self.site.close('small-shift', 'small')['receipts'], [])

    def test_conflict_completed(self):
        self.site.prepare('one', ['a'], 'one-ok')
        self.site.prepare('two', ['b'], 'two-ok')
        self.site.open('other-lecture', 'other-desk')
        original = self.site.ok('/changes', order('show', 'one-ok'))
        before = self.site.ok('/stations/desk')
        self.expect_status(409, '/changes', order('show', 'two-ok'))
        self.expect_status(409, '/changes', order('show', 'one-ok', 'other-desk'))
        self.assertEqual(self.site.ok('/changes', order('show', 'one-ok')), original)
        self.assertEqual(self.site.ok('/stations/desk'), before)
        self.assertEqual(self.site.ok('/stations/other-desk')['sequence'], 0)

    def test_conflict_pending(self):
        self.site.prepare('one', ['a'], 'one-ok')
        self.site.prepare('two', ['b'], 'two-ok')
        with self.site.boundary('show', 'before') as gate:
            response = self.site.submit('/changes', order('show', 'one-ok'))
            gate.wait()
            self.expect_status(409, '/changes', order('show', 'two-ok'))
            self.assertEqual(self.site.ok('/stations/desk')['sequence'], 0)
            gate.proceed.set()
            status, receipt = response.result(timeout=20)
        self.assertEqual(status, 200, receipt)
        self.assertEqual((receipt['approval_id'], receipt['sequence'], receipt['pins']), ('one-ok', 1, [P1]))

    def test_precommit_loss_and_resume(self):
        self.site.prepare('map', ['b'], 'approved')
        request = order('lost-before', 'approved')
        self.site.mark('pointer', [P1])
        with self.site.boundary('lost-before', 'before', drop=True) as gate:
            response = self.site.submit('/changes', request)
            gate.wait()
            self.expect_status(202, '/changes/lost-before')
            self.assertEqual(self.site.ok('/stations/desk')['sequence'], 0)
            gate.proceed.set()
            self.assertEqual(response.result(timeout=20), (202, {'status': 'pending', 'request_id': 'lost-before'}))
            self.assertIsNone(gate.receipt)
        self.site.restart()
        self.expect_status(202, '/changes/lost-before')
        self.site.mark('pointer', [P3])
        receipt = self.site.ok('/changes', request)
        self.assertEqual((receipt['sequence'], receipt['pins']), (1, [P2, P3]))
        self.assertEqual(self.site.ok('/changes/lost-before'), receipt)

    def test_postcommit_retry(self):
        self.site.prepare('map', ['b'], 'approved')
        self.site.mark('pointer', [P1])
        request = order('lost-after', 'approved')
        with self.site.boundary('lost-after', 'after', drop=True) as gate:
            response = self.site.submit('/changes', request)
            gate.wait()
            self.assertEqual(self.site.ok('/stations/desk')['pins'], [P1, P2])
            self.assertEqual(self.site.mark('pointer', [])['pins'], [P2])
            gate.proceed.set()
            self.assertEqual(response.result(timeout=20), (202, {'status': 'pending', 'request_id': 'lost-after'}))
        self.site.restart()
        original = self.site.ok('/changes', request)
        self.assertEqual(original, gate.receipt)
        self.assertEqual((original['approval_id'], original['origin'], original['sequence'], original['pins']), (
            'approved', {'draft_id': 'map', 'draft_revision': 1, 'observation_version': 'night:1'}, 1, [P1, P2],
        ))
        current = self.site.ok('/stations/desk')
        self.assertEqual((current['sequence'], current['pins']), (1, [P2]))
        self.assertEqual(self.site.close()['receipts'], [original])

    def test_readback_after_reopen_uses_first_receipt(self):
        self.site.prepare('map', ['b'], 'approved')
        self.site.mark('pointer', [P3])
        request = order('readback', 'approved')
        with self.site.boundary('readback', 'after', drop=True) as gate:
            gate.proceed.set()
            self.expect_status(202, '/changes', request)
            gate.wait()
        current = self.site.mark('pointer', [])
        self.site.restart()
        receipt = self.site.ok('/changes/readback')
        self.assertEqual(receipt, gate.receipt)
        self.assertEqual(self.site.ok('/changes', request), receipt)
        self.assertEqual((receipt['sequence'], receipt['pins']), (1, [P2, P3]))
        self.assertEqual(self.site.ok('/stations/desk'), current)
        emit_scenario(
            'readback.live_vs_first', input_record={'request': request, 'marker_at_commit': [P3], 'marker_after': []},
            expected=[P2, P3], actual=receipt['pins'], downstream_expected=[P2], downstream_actual=current['pins'],
            code_paths=['release/lookup.py', 'release/deliveries.py', 'board/activation.py', 'board/display.py'],
            oracle='当次首执保留第 2、3 针，重开后当前台面按撤标结果只显示第 2 针。',
        )

    def test_unknown_request_and_approval(self):
        self.expect_status(404, '/changes/unknown')
        self.expect_status(404, '/changes', order('unknown', 'missing'))
        self.expect_status(404, '/changes/unknown')
