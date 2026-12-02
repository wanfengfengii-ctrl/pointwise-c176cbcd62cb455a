from tests.support import ServiceCase, origin, scenario


class CutTests(ServiceCase):
    def test_half_open_cut(self):
        draft = self.freeze(('A', 1, 4))
        self.assertEqual(draft['sample_rate'], 8000)
        self.assertEqual(draft['range'], [0, 3])
        self.assertEqual(draft['samples'], [4, 6, 8])
        self.assertEqual(draft['origins'], [origin(0, 'A', 1), origin(1, 'A', 2), origin(2, 'A', 3)])

    def test_cut_out_of_range(self):
        error = self.freeze(('A', 1, 5), status=400)
        self.assertEqual(error['error'], 'bad_request')
        self.assertEqual(self.count('drafts'), 0)

    def test_new_draft_preserves_previous(self):
        original = self.freeze(('A', 1, 4))
        newer = self.freeze(('A', 0, 2))
        self.assertNotEqual(original['draft_id'], newer['draft_id'])
        self.assertEqual(newer['samples'], [2, 4])
        self.assertEqual(newer['origins'], [origin(0, 'A', 0), origin(1, 'A', 1)])
        self.listen(original, 'old', 0, 3)
        release = self.release(original)
        self.assertEqual(release['samples'], [4, 6, 8])
        self.assertEqual(release['origins'], [origin(0, 'A', 1), origin(1, 'A', 2), origin(2, 'A', 3)])

    def test_inner_end(self):
        draft = self.freeze(('A', 1, 3))
        self.assertEqual(draft['samples'], [4, 6])
        self.assertEqual(draft['range'], [0, 2])
        self.assertEqual(draft['origins'], [origin(0, 'A', 1), origin(1, 'A', 2)])

    def test_segment_origin(self):
        draft = self.freeze(('A', 1, 3), ('E', 2, 4))
        expected = {'samples': [4, 6, 6, 8], 'boundary': [origin(1, 'A', 2), origin(2, 'E', 2)]}
        actual = {'samples': draft['samples'], 'boundary': draft['origins'][1:3]}
        self.assertEqual(actual, expected)
        self.assertEqual(draft['origins'], [origin(0, 'A', 1), origin(1, 'A', 2),
                                           origin(2, 'E', 2), origin(3, 'E', 3)])
        first = self.listen(draft, 'window', 1, 3)
        self.assertEqual(first['samples'], [6, 6])
        self.listen(draft, 'edges', 0, 4)
        issued = self.release(draft)
        downstream_actual = issued['origins'][1:3]
        self.assertEqual(downstream_actual, expected['boundary'])
        scenario('freeze-cut.segment_origin', {'cuts': [['A', 1, 3], ['E', 2, 4]]},
                 expected, actual, expected['boundary'], downstream_actual,
                 ['editions/timeline.py', 'editions/resolve.py', 'delivery/origins.py'],
                 '按提交顺序取 A 的原帧 1、2 和 E 的原帧 2、3。两个中间样值相同，录次不同。')

    def test_source_and_rate(self):
        self.record('low', [7, 8], 4000)
        cases = [
            ((('A', 0, 1), ('missing', 0, 1)), 404, 'recording_not_found'),
            ((('A', 0, 1), ('low', 0, 1)), 400, 'bad_request'),
            ((('A', 2, 2),), 400, 'bad_request'),
            ((('A', False, 2),), 400, 'bad_request'),
            ((('A', 1, 2.0),), 400, 'bad_request'),
            ((), 400, 'bad_request'),
        ]
        for cuts, status, error in cases:
            with self.subTest(cuts=cuts):
                self.assertEqual(self.freeze(*cuts, status=status)['error'], error)
        self.assertEqual(self.count('drafts'), 0)
