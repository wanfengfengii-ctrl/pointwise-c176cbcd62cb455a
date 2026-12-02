from tests.support import ServiceCase, origin


class ReleaseTests(ServiceCase):
    def test_release_requires_coverage(self):
        draft = self.freeze(('A', 1, 4))
        first = self.listen(draft, 'partial', 0, 2)
        self.assertEqual(first['delivered'], [0, 2])
        self.assertEqual(self.coverage(draft)['missing'], [[2, 3]])
        result = self.release(draft, status=409)
        self.assertEqual(result, {'error': 'coverage_incomplete', 'missing': [[2, 3]]})
        self.assertEqual(self.count('releases'), 0)

    def test_reopen_after_publication(self):
        draft = self.freeze(('A', 1, 4))
        receipt = self.listen(draft, 'original', 0, 3)
        original = self.release(draft)
        self.record('B', [6, 4, 10])
        newer = self.freeze(('B', 1, 3))
        self.assertNotEqual(newer['draft_id'], draft['draft_id'])
        self.assertEqual(newer['samples'], [4, 10])
        self.restart()
        self.assertEqual(self.read_release(original), original)
        self.assertEqual(original['samples'], [4, 6, 8])
        self.assertEqual(original['origins'], [origin(0, 'A', 1), origin(1, 'A', 2), origin(2, 'A', 3)])
        self.assertEqual(original['receipt_ids'], ['original'])
        self.assertEqual(self.receipt('original'), receipt)

    def test_resume_and_issue(self):
        draft = self.freeze(('A', 1, 4))
        self.restart(limit=2)
        first = self.listen(draft, 'q1', 0, 3)
        self.assertEqual(first['samples'], [4, 6])
        self.assertEqual(self.release(draft, status=409)['missing'], [[2, 3]])
        self.assertEqual(self.count('releases'), 0)
        second = self.listen(draft, 'q2', 2, 3)
        self.assertEqual(second['samples'], [8])
        result = self.release(draft)
        self.assertEqual(self.count('releases'), 1)
        self.assertEqual(result['samples'], [4, 6, 8])
        self.assertEqual(result['receipt_ids'], ['q1', 'q2'])
        self.assertEqual(self.read_release(result), result)

    def test_unknown_draft(self):
        result = self.release({'draft_id': 999}, status=404)
        self.assertEqual(result['error'], 'draft_not_found')
        self.assertEqual(self.count('releases'), 0)

    def test_multiple_receipts(self):
        draft = self.freeze(('A', 1, 4))
        self.listen(draft, 'short', 0, 1)
        self.listen(draft, 'qz', 0, 2)
        self.listen(draft, 'q1', 0, 2)
        self.listen(draft, 'q2', 2, 3)
        result = self.release(draft)
        self.assertEqual(result['receipt_ids'], ['q1', 'q2'])
        self.restart()
        original = self.read_release(result)
        self.assertEqual(original, result)
        self.assertEqual([self.receipt(key)['delivered'] for key in original['receipt_ids']], [[0, 2], [2, 3]])
        self.assertEqual(original['samples'], [4, 6, 8])

    def test_release_key(self):
        first_draft = self.freeze(('A', 0, 2))
        self.listen(first_draft, 'first', 0, 2)
        first = self.release(first_draft)
        second_draft = self.freeze(('E', 2, 4))
        self.listen(second_draft, 'second', 0, 2)
        second = self.release(second_draft)
        self.assertNotEqual(first['release_id'], second['release_id'])
        self.assertEqual(first['samples'], [2, 4])
        self.assertEqual(second['samples'], [6, 8])
        self.assertEqual(first['receipt_ids'], ['first'])
        self.assertEqual(second['receipt_ids'], ['second'])
        self.assertEqual(first['origins'], [origin(0, 'A', 0), origin(1, 'A', 1)])
        self.assertEqual(second['origins'], [origin(0, 'E', 2), origin(1, 'E', 3)])
        self.restart()
        self.assertEqual(self.read_release(first), first)
        self.assertEqual(self.read_release(second), second)
        self.assertEqual(self.read_release({'release_id': 999}, status=404), {'error': 'release_not_found'})

    def test_unknown_release(self):
        result = self.read_release({'release_id': 999}, status=404)
        self.assertEqual(result, {'error': 'release_not_found'})
