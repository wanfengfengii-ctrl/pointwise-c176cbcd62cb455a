from delivery.__main__ import initialize_database
from tests.support import ServiceCase, origin


class RecordingTests(ServiceCase):
    def test_invalid_recording(self):
        baseline = self.count('recordings')
        invalid = [
            {'sample_rate': 8000}, {'sample_rate': 8000, 'samples': []},
            {'sample_rate': 8000, 'samples': [1, None]},
            {'sample_rate': 8000, 'samples': [1, True]},
            {'sample_rate': 8000, 'samples': [1, 2.5]},
            {'sample_rate': 0, 'samples': [1]}, {'sample_rate': True, 'samples': [1]},
            {'sample_rate': 8000.0, 'samples': [1]}, {'samples': [1]},
        ]
        for item in invalid:
            with self.subTest(item=item):
                result = self.api('POST', '/recordings', {'recording_id': 'bad', **item}, 400)
                self.assertEqual(result['error'], 'bad_request')
        self.assertEqual(self.count('recordings'), baseline)
        self.freeze(('bad', 0, 1), status=404)

    def test_record_identity(self):
        value = -(2**80) + 1
        first = self.record('B', [value, 4, 10])
        self.assertEqual(first, {'recording_id': 'B', 'sample_rate': 8000, 'frame_count': 3, 'range': [0, 3]})
        draft = self.freeze(('B', 0, 3))
        self.assertEqual(self.record('B', [value, 4, 10]), first)
        self.assertEqual(self.record('B', [value, 4, 11], status=409)['error'], 'recording_conflict')
        self.record('B', [value, 4, 10], rate=4000, status=409)
        self.assertEqual(self.count('recordings'), 3)
        self.assertEqual(self.listen(draft, 'original-B', 0, 3)['samples'], [value, 4, 10])


class InitializationTests(ServiceCase):
    seed_samples = False

    def test_seed_preservation(self):
        self.record('A', [12, 14, 16, 18])
        original = self.freeze(('A', 1, 4))
        self.freeze(('E', 0, 4), status=404)
        self.stop()
        initialize_database(self.db_path)
        initialize_database(self.db_path)
        self.start()
        self.assertEqual(self.count('recordings'), 2)
        self.assertEqual(self.count('drafts'), 1)
        self.assertEqual(self.listen(original, 'staff-A', 0, 3)['samples'], [14, 16, 18])
        self.assertEqual(self.release(original)['origins'], [origin(0, 'A', 1), origin(1, 'A', 2), origin(2, 'A', 3)])
        seeded = self.freeze(('E', 0, 4))
        self.assertEqual(seeded['samples'], [2, 4, 6, 8])
        self.assertEqual(seeded['origins'][0], origin(0, 'E', 0))
