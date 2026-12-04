from tests.support import FULL_VIEW, P1, P2, TheatreTest, emit_scenario


class PreparationTests(TheatreTest):
    def test_bad_observation_is_atomic(self):
        original = self.site.ok('/observations/night:1')
        draft = self.site.draft('map', ['a'])
        valid = {'point_id': 'first', 'row': 2, 'column': 3, 'source': 'revision sheet'}
        for bad in (
            {'point_id': 'second', 'row': -1},
            {'point_id': 'second', 'row': 8},
            {'point_id': 'second', 'row': True},
            {'point_id': 'second', 'column': 1.0},
            {'point_id': 'second', 'source': ' '},
            {'point_id': 'first'},
        ):
            with self.subTest(bad=bad):
                self.expect_status(400, '/observations', {
                    'observation_id': 'night', 'points': [valid, {**valid, **bad}],
                })
                self.expect_status(404, '/observations/night:2')
        self.assertEqual(self.site.ok('/observations/night:1'), original)
        self.assertEqual(self.site.ok('/drafts/map'), draft)
        accepted = self.site.ok('/observations', {'observation_id': 'night', 'points': [valid]})
        self.assertEqual((accepted['version'], accepted['points']), ('night:2', [valid]))

    def test_previous_revision_is_still_selectable(self):
        original = self.site.draft('old', ['a'])
        new_point = {'point_id': 'a', 'row': 0, 'column': 2, 'source': 'corrected guide'}
        version = self.site.ok('/observations', {'observation_id': 'night', 'points': [new_point]})['version']
        renewed = self.site.draft('new', ['a'], version=version)
        self.assertEqual(self.site.ok('/drafts/old'), original)
        self.assertEqual(self.site.draft('copy-old', ['a'])['sources'], original['sources'])
        self.assertEqual(original['pins'], [P1])
        self.assertEqual(renewed['pins'], [P2])
        self.assertEqual(renewed['sources'][0]['points'], [{'observation_version': 'night:2', **new_point}])

    def test_reopen_initialization_preserves_edits(self):
        corrected = self.site.ok('/observations', self.sample)
        self.site.draft('edited', ['a'])
        revised = self.site.draft('edited', ['b'], version='night:2')
        self.site.restart()
        self.assertEqual(self.site.ok('/observations/night:2'), corrected)
        self.assertEqual(self.site.ok('/drafts/edited'), revised)
        self.assertEqual(self.site.ok('/observations', self.sample)['version'], 'night:3')

    def test_projection_and_collision_sources(self):
        viewport = {'top': 0, 'left': 0, 'rows': 2, 'columns': 2}
        selected = ['b', 'a-near', 'a']
        saved = self.site.draft('collision', selected, viewport=viewport)
        expected_sources = [{
            'pin': P1,
            'points': [
                {'observation_version': 'night:1', 'point_id': 'a', 'row': 0, 'column': 0, 'source': 'guide A'},
                {'observation_version': 'night:1', 'point_id': 'a-near', 'row': 1, 'column': 1, 'source': 'guide A2'},
            ],
        }]
        self.assertEqual(saved['pins'], [P1])
        self.assertEqual(saved['sources'], expected_sources)
        reordered = self.site.draft('reordered', list(reversed(selected)), viewport=viewport)
        self.assertEqual(reordered['sources'], expected_sources)
        approved = self.site.approve('collision', 'collision-ok')
        self.assertEqual(approved['sources'], expected_sources)
        self.site.open()
        receipt = self.site.ok('/changes', {'request_id': 'collision-show', 'station_id': 'desk', 'approval_id': 'collision-ok'})
        self.assertEqual(receipt['pins'], [P1])
        self.assertEqual(receipt['origin'], {'draft_id': 'collision', 'draft_revision': 1, 'observation_version': 'night:1'})
        emit_scenario(
            'projection', input_record={'viewport': viewport, 'point_ids': selected, 'observation': self.sample},
            expected={'pins': [P1], 'sources': expected_sources},
            actual={'pins': saved['pins'], 'sources': saved['sources']},
            downstream_expected={'pins': [P1], 'sources': expected_sources},
            downstream_actual={'pins': receipt['pins'], 'sources': approved['sources']},
            code_paths=['layout/viewport.py', 'layout/projection.py', 'release/approval.py', 'board/activation.py'],
            oracle='手算半开区间 [0,2)，窗内两星均落在第零针，列 2 上的星不参与。',
        )

    def test_viewport_edges_and_relative_coordinates(self):
        viewport = {'top': 2, 'left': 2, 'rows': 3, 'columns': 3}
        points = ['row-out', 'col-in', 'col-out', 'row-in']
        draft = self.site.draft('edges', points, viewport=viewport)
        self.assertEqual(draft['pins'], [[0, 1], [1, 0]])
        self.assertEqual([[point['point_id'] for point in entry['points']] for entry in draft['sources']],
                         [['col-in'], ['row-in']])

    def test_empty_proof_and_approval(self):
        viewport = {'top': 0, 'left': 0, 'rows': 1, 'columns': 1}
        for draft_id, point_ids in (('empty', []), ('clipped', ['b'])):
            draft = self.site.draft(draft_id, point_ids, viewport=viewport)
            approval = self.site.approve(draft_id, f'{draft_id}-ok')
            self.assertEqual((draft['pins'], draft['sources']), ([], []))
            self.assertEqual((approval['pins'], approval['sources']), ([], []))

    def test_invalid_proof_preserves_current_revision(self):
        original = self.site.draft('kept', ['a'])
        base = {'draft_id': 'kept', 'observation_version': 'night:1', 'point_ids': ['a'], 'viewport': FULL_VIEW}
        for override in (
            {'point_ids': ['missing']}, {'point_ids': ['a', 'a']}, {'point_ids': [False]},
            {'viewport': {**FULL_VIEW, 'rows': 0}}, {'viewport': {**FULL_VIEW, 'left': 1}},
            {'viewport': {**FULL_VIEW, 'top': False}},
        ):
            with self.subTest(override=override):
                self.expect_status(400, '/drafts', {**base, **override})
        self.expect_status(404, '/drafts', {**base, 'draft_id': 'new-invalid', 'observation_version': 'unknown:1'})
        self.expect_status(404, '/drafts/new-invalid')
        self.assertEqual(self.site.ok('/drafts/kept'), original)
        self.assertEqual(self.site.draft('kept', ['b'])['revision'], 2)
