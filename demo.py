import json

from tests.support import P1, P2, P3, Theatre, emit_scenario, order, sample_input


def require_equal(actual, expected):
    if actual != expected:
        raise AssertionError(f'expected {expected!r}, got {actual!r}')


def main():
    with Theatre() as site:
        observation = site.ok('/observations', sample_input())
        require_equal(observation['version'], 'night:1')
        viewport = {'top': 0, 'left': 0, 'rows': 2, 'columns': 2}
        selected = ['b', 'a-near', 'a']
        draft = site.draft('opening-chart', selected, viewport=viewport)
        source_ids = [point['point_id'] for entry in draft['sources'] for point in entry['points']]
        require_equal(draft['pins'], [P1])
        require_equal(source_ids, ['a', 'a-near'])
        first_approval = site.approve('opening-chart', 'approved-opening')
        require_equal(first_approval['sources'], draft['sources'])
        site.prepare('second-chart', ['b'], 'approved-second')
        site.open()
        site.mark('pointer', [P3])
        first_request = order('opening-change', 'approved-opening')
        with site.boundary('opening-change', 'after', drop=True) as gate:
            gate.proceed.set()
            require_equal(site.request('/changes', first_request), (202, {
                'status': 'pending', 'request_id': 'opening-change',
            }))
            gate.wait()
        site.mark('pointer', [])
        second = site.ok('/changes', order('second-change', 'approved-second'))
        first = site.ok('/changes/opening-change')
        require_equal(first, gate.receipt)
        require_equal((first['sequence'], first['pins']), (1, [P1, P3]))
        require_equal((second['sequence'], second['pins']), (2, [P2]))
        require_equal(site.ok('/stations/desk')['pins'], [P2])
        sealed = site.close()
        require_equal(sealed['receipts'], [first, second])
        site.restart()
        require_equal(site.ok('/handovers/shift'), sealed)
        emit_scenario(
            'projection', input_record={'viewport': viewport, 'point_ids': selected},
            expected={'pins': [P1], 'point_ids': ['a', 'a-near']},
            actual={'pins': draft['pins'], 'point_ids': source_ids},
            downstream_expected=[P1, P3], downstream_actual=first['pins'],
            code_paths=['layout/projection.py', 'release/approval.py', 'board/activation.py'],
            oracle='a 与 a-near 落同一针，b 在视窗外。首笔实显再并入讲师的第 3 针。',
        )
        print(json.dumps({'current': site.ok('/stations/desk'), 'handover': sealed}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
