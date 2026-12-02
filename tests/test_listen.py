from tests.support import ServiceCase, scenario


class ListenTests(ServiceCase):
    def test_interrupted_prefix(self):
        draft = self.freeze(('A', 1, 4))
        self.restart(limit=2)
        receipt = self.listen(draft, 'q1', 0, 3)
        self.assertEqual(receipt['requested'], [0, 3])
        self.assertEqual(receipt['delivered'], [0, 2])
        self.assertEqual(receipt['samples'], [4, 6])
        self.assertEqual(self.observed[0].attempts, [(0, 4), (1, 6), (2, 8)])
        self.assertEqual(self.observed[0].receiver.received, [(0, 4), (1, 6)])
        self.assertEqual(self.receipt('q1'), receipt)
        coverage = self.coverage(draft)
        expected = {'reviewed': [[0, 2]], 'missing': [[2, 3]]}
        actual = {field: coverage[field] for field in expected}
        self.assertEqual(actual, expected)
        scenario('short-listen', {'request': [0, 3], 'cut': ['A', 1, 4], 'stop_after': 2},
                 [0, 2], receipt['delivered'], expected, actual,
                 ['playback/output.py', 'playback/receipts.py', 'qualification/coverage.py'],
                 '接收端依次确认稿拍 0、1。请求第 2 拍未确认，整稿仅欠末拍。')

    def test_reuse_with_changed_range(self):
        draft = self.freeze(('A', 1, 4))
        first = self.listen(draft, 'same', 0, 2)
        error = self.listen(draft, 'same', 1, 3, status=409)
        self.assertEqual(error['error'], 'request_conflict')
        self.assertEqual(self.receipt('same'), first)
        self.assertEqual(len(self.observed), 1)

    def test_overlapping_receipts(self):
        draft = self.freeze(('A', 1, 4))
        self.listen(draft, 'right', 1, 3)
        self.listen(draft, 'left', 0, 2)
        self.assertEqual(self.coverage(draft), {
            'draft_id': draft['draft_id'], 'reviewed': [[0, 3]], 'missing': [],
        })

    def test_resume_after_short_listen(self):
        draft = self.freeze(('A', 1, 4))
        self.restart(limit=2)
        self.listen(draft, 'q1', 0, 3)
        receipt = self.listen(draft, 'q2', 2, 3)
        self.assertEqual(receipt['samples'], [8])
        self.assertEqual(receipt['delivered'], [2, 3])
        self.assertEqual(self.observed[-1].receiver.received, [(2, 8)])
        self.assertEqual(self.coverage(draft)['missing'], [])

    def test_empty_prefix(self):
        draft = self.freeze(('A', 1, 4))
        self.restart(limit=0)
        first = self.listen(draft, 'zero', 1, 3)
        self.assertEqual(first['delivered'], [1, 1])
        self.assertEqual(first['samples'], [])
        self.assertEqual(self.observed[0].attempts, [(1, 6)])
        self.assertEqual(self.observed[0].receiver.received, [])
        self.assertEqual(self.receipt('zero'), first)
        self.assertEqual(self.coverage(draft), {'draft_id': draft['draft_id'], 'reviewed': [], 'missing': [[0, 3]]})

    def test_replay_after_reopen(self):
        draft = self.freeze(('A', 1, 4))
        self.restart(limit=1)
        first = self.listen(draft, 'return', 0, 3)
        self.assertEqual(first['delivered'], [0, 1])
        self.restart()
        self.assertEqual(self.listen(draft, 'return', 0, 3), first)
        self.assertEqual(self.listen(draft, 'return', 1, 3, status=409)['error'], 'request_conflict')
        other = self.freeze(('E', 1, 4))
        self.listen(other, 'return', 0, 3, status=409)
        self.assertEqual(self.receipt('return'), first)
        self.assertEqual(self.count('receipts'), 1)
        self.assertEqual(len(self.observed), 1)
        self.assertEqual(self.observed[0].receiver.received, [(0, 4)])

    def test_lookup_and_range(self):
        draft = self.freeze(('A', 1, 4))
        missing = {'draft_id': draft['draft_id'] + 1}
        self.assertEqual(self.listen(missing, 'unknown', 0, 1, status=404)['error'], 'draft_not_found')
        self.assertEqual(self.coverage(missing, status=404)['error'], 'draft_not_found')
        self.assertEqual(self.receipt('unknown', status=404)['error'], 'receipt_not_found')
        for start, end in ((-1, 1), (1, 1), (3, 2), (0, 4), (False, 1), (0, 2.0)):
            with self.subTest(start=start, end=end):
                self.assertEqual(self.listen(draft, 'invalid', start, end, status=400)['error'], 'bad_request')
        self.assertEqual(self.count('receipts'), 0)
        self.assertEqual(self.observed, [])

    def test_one_beat_gap(self):
        draft = self.freeze(('A', 0, 4))
        left = self.listen(draft, 'left', 0, 1)
        right = self.listen(draft, 'right', 2, 4)
        self.assertEqual(self.receipt('left')['delivered'], left['delivered'])
        self.assertEqual(self.receipt('right')['delivered'], right['delivered'])
        self.assertEqual(self.coverage(draft), {
            'draft_id': draft['draft_id'], 'reviewed': [[0, 1], [2, 4]], 'missing': [[1, 2]],
        })
        self.assertEqual(self.release(draft, status=409)['missing'], [[1, 2]])

    def test_draft_isolation(self):
        first = self.freeze(('A', 1, 4))
        second = self.freeze(('E', 1, 4))
        self.assertEqual(first['samples'], second['samples'])
        self.assertNotEqual(first['origins'], second['origins'])
        self.listen(first, 'first-only', 0, 3)
        self.assertEqual(self.coverage(first)['reviewed'], [[0, 3]])
        self.assertEqual(self.coverage(second)['reviewed'], [])
        self.assertEqual(self.coverage(second)['missing'], [[0, 3]])
