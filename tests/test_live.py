import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.parse import quote

from delivery.__main__ import connect_database, initialize_database
from delivery.http import serve_http
from playback.output import LocalSampleSink


class GatedSink(LocalSampleSink):
    def __init__(self, blocked_beat):
        super().__init__()
        self.blocked_beat = blocked_beat
        self.entered = Event()
        self.resume = Event()
        self.attempts = []

    def accept(self, beat, sample):
        self.attempts.append((beat, sample))
        if beat == self.blocked_beat:
            self.entered.set()
            if not self.resume.wait(20):
                raise TimeoutError('receiver gate was not released')
        return super().accept(beat, sample)


class LiveCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='live-test-')
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'live.sqlite3'
        initialize_database(self.path)
        self.server = None
        self.receivers = Queue()
        self.addCleanup(self.stop)

    def start(self):
        self.server = serve_http(
            lambda: connect_database(self.path), sink_factory=self.receivers.get_nowait)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02})
        self.thread.start()

    def stop(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None

    def raw(self, method, path, payload=None):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=20)
        with closing(connection):
            body = json.dumps(payload).encode('utf-8') if payload is not None else None
            headers = {'Content-Type': 'application/json'} if payload is not None else {}
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                return response.status, json.load(response)

    def api(self, method, path, payload=None, status=200):
        actual_status, actual = self.raw(method, path, payload)
        self.assertEqual(actual_status, status, (method, path, actual))
        return actual

    def freeze(self, sample='A'):
        return self.api('POST', '/drafts', {
            'cuts': [{'recording_id': sample, 'start': 1, 'end': 4}]}, status=201)

    def submit(self, payload):
        return self.raw('POST', '/listens', payload)

    def live(self, draft, request_id, start, end):
        return {'draft_id': draft['draft_id'], 'request_id': request_id,
                'start': start, 'end': end, 'live': True}

    def coverage(self, draft):
        return self.api('GET', "/drafts/{}/coverage".format(draft['draft_id']))

    def release(self, draft, status=201):
        return self.api('POST', '/releases', {'draft_id': draft['draft_id']}, status=status)


class LiveListenTests(LiveCase):
    def test_natural_end_keeps_original_format(self):
        self.receivers.put(LocalSampleSink())
        self.start()
        draft = self.freeze()
        receipt = self.api('POST', '/listens', self.live(draft, 'q', 0, 3))
        self.assertEqual(receipt['delivered'], [0, 3])
        self.assertEqual(receipt['samples'], [4, 6, 8])
        self.assertNotIn('status', receipt)
        self.assertEqual(self.api('GET', '/listens/q'), receipt)
        released = self.release(draft)
        self.assertEqual(released['receipt_ids'], ['q'])
        self.assertNotIn('receipt_uses', released)
        self.assertEqual(self.api('POST', '/listens/q/cancel', {}, status=409)['error'],
                         'request_conflict')

    def test_early_sign_then_cancel(self):
        gate = GatedSink(1)
        self.receivers.put(LocalSampleSink())
        self.receivers.put(gate)
        self.start()
        draft = self.freeze()
        target = {'draft_id': draft['draft_id']}
        self.api('POST', '/listens', {**target, 'request_id': 'tail', 'start': 1, 'end': 3})
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(self.submit, self.live(draft, 'q', 0, 3))
        try:
            self.assertTrue(gate.entered.wait(10))
            self.assertEqual(gate.received, [(0, 4)])
            waiting = self.coverage(draft)
            self.assertEqual(waiting['reviewed'], [[0, 3]])
            self.assertEqual(waiting['missing'], [])
            snapshot_status, snapshot = pending.result(timeout=5)
            self.assertIn(snapshot_status, (200, 202))
            self.assertEqual(snapshot['delivered'], [0, 1])
            replay = self.api('POST', '/listens', self.live(draft, 'q', 0, 3), status=202)
            self.assertEqual(replay['delivered'], [0, 1])
            self.assertEqual(self.api('GET', '/listens/q', status=202)['delivered'], [0, 1])
            signed = self.release(draft)
            self.assertEqual(signed['receipt_ids'], ['q', 'tail'])
            self.assertEqual(signed['receipt_uses'], [
                {'receipt_id': 'q', 'used': [0, 1]},
                {'receipt_id': 'tail', 'used': [1, 3]},
            ])
            cancelled = self.api('POST', '/listens/q/cancel', {})
            self.assertEqual(cancelled['status'], 'cancelled')
            refused = self.release(draft, status=409)
            self.assertEqual(refused['missing'], [[0, 1]])
        finally:
            gate.resume.set()
        self.assertIn(pending.result(timeout=10)[0], (200, 202))
        self.assertEqual(gate.attempts, [(0, 4), (1, 6)])
        # The already signed package keeps its original use ranges.
        original = self.api('GET', '/releases/{}'.format(signed['release_id']))
        self.assertEqual(original, signed)
        self.assertEqual(self.coverage(draft)['missing'], [[0, 1]])
        self.assertEqual(self.api('GET', '/listens/q'), cancelled)
        self.assertEqual(self.api('POST', '/listens/q/cancel', {})['status'], 'cancelled')
        self.receivers.put(LocalSampleSink())
        self.api('POST', '/listens', self.live(draft, 'q2', 0, 3))
        self.assertEqual(self.coverage(draft)['missing'], [])

    def test_cancel_before_sign_withdraws(self):
        gate = GatedSink(1)
        self.receivers.put(gate)
        self.start()
        draft = self.freeze()
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(self.submit, self.live(draft, 'q', 0, 3))
        try:
            self.assertTrue(gate.entered.wait(10))
            self.assertEqual(gate.received, [(0, 4)])
            cancelled = self.api('POST', '/listens/q/cancel', {})
            self.assertEqual(cancelled['requested'], [0, 3])
            self.assertEqual(cancelled['status'], 'cancelled')
            refused = self.release(draft, status=409)
            self.assertEqual(refused['missing'], [[0, 3]])
        finally:
            gate.resume.set()
        final_status, final = pending.result(timeout=10)
        self.assertIn(final_status, (200, 202))
        self.assertEqual(final['status'], 'cancelled')
        self.assertEqual(gate.attempts, [(0, 4), (1, 6)])
        self.assertEqual(self.coverage(draft)['missing'], [[0, 3]])
        self.assertEqual(self.api('GET', '/listens/q'), cancelled)

    def test_one_live_per_draft_and_conflicts(self):
        gate = GatedSink(1)
        self.receivers.put(gate)
        self.receivers.put(LocalSampleSink())
        self.start()
        draft = self.freeze()
        other = self.freeze('E')
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(self.submit, self.live(draft, 'q', 0, 3))
        try:
            self.assertTrue(gate.entered.wait(10))
            self.assertEqual(self.api('POST', '/listens', self.live(draft, 'r', 0, 3),
                                      status=409)['error'], 'request_conflict')
            self.assertEqual(self.api('POST', '/listens', {
                'draft_id': draft['draft_id'], 'request_id': 'q', 'start': 0, 'end': 3},
                status=409)['error'], 'request_conflict')
            self.assertEqual(self.api('POST', '/listens', self.live(draft, 'q', 0, 2),
                                      status=409)['error'], 'request_conflict')
            self.assertEqual(self.api('POST', '/listens', {
                'draft_id': draft['draft_id'], 'request_id': 'q', 'start': 1, 'end': 3},
                status=409)['error'], 'request_conflict')
            self.api('POST', '/listens', {'draft_id': other['draft_id'],
                                          'request_id': 'elsewhere', 'start': 0, 'end': 3})
            self.assertEqual(self.api('POST', '/listens', self.live(
                {'draft_id': 99}, 'x', 0, 1), status=404)['error'], 'draft_not_found')
            self.assertEqual(self.api('POST', '/listens', {
                'draft_id': draft['draft_id'], 'request_id': 'x',
                'start': 0, 'end': 1, 'live': 'yes'}, status=400)['error'], 'bad_request')
        finally:
            gate.resume.set()
        # Waiting requests may answer 202 or the final receipt either way.
        final_status, final = pending.result(timeout=10)
        self.assertIn(final_status, (200, 202))
        self.assertEqual(final['delivered'], [0, 3])

    def test_reopen_cancels_unfinished(self):
        gate = GatedSink(1)
        self.receivers.put(gate)
        self.start()
        draft = self.freeze()
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(self.submit, self.live(draft, 'q', 0, 3))
        try:
            self.assertTrue(gate.entered.wait(10))
            self.stop()
            initialize_database(self.path)
            self.start()
            recovered = self.api('GET', '/listens/q')
            self.assertEqual(recovered['status'], 'cancelled')
            self.assertEqual(self.coverage(draft)['missing'], [[0, 3]])
        finally:
            gate.resume.set()
        final_status, final = pending.result(timeout=10)
        self.assertIn(final_status, (200, 202))
        self.assertEqual(final['status'], 'cancelled')

    def test_query_is_read_only_and_unknown(self):
        self.receivers.put(LocalSampleSink())
        self.start()
        draft = self.freeze()
        receipt = self.api('POST', '/listens', self.live(draft, 'q', 0, 3))
        self.api('GET', '/listens/q')
        self.assertEqual(self.api('GET', '/listens/missing', status=404)['error'],
                         'receipt_not_found')
        self.assertEqual(self.api('POST', '/listens/missing/cancel', {}, status=404)['error'],
                         'receipt_not_found')
        self.assertEqual(receipt['samples'], [4, 6, 8])

    def test_signed_use_ranges_survive_reopen(self):
        gate = GatedSink(1)
        self.receivers.put(LocalSampleSink())
        self.receivers.put(gate)
        self.start()
        draft = self.freeze()
        target = {'draft_id': draft['draft_id']}
        self.api('POST', '/listens', {**target, 'request_id': 'tail', 'start': 1, 'end': 3})
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(self.submit, self.live(draft, 'q', 0, 3))
        try:
            self.assertTrue(gate.entered.wait(10))
            signed = self.release(draft)
            self.assertEqual(signed['samples'], [4, 6, 8])
            self.assertEqual(signed['receipt_uses'], [
                {'receipt_id': 'q', 'used': [0, 1]},
                {'receipt_id': 'tail', 'used': [1, 3]},
            ])
            self.stop()
        finally:
            gate.resume.set()
        pending.result(timeout=10)
        initialize_database(self.path)
        self.start()
        original = self.api('GET', '/releases/{}'.format(signed['release_id']))
        self.assertEqual(original['receipt_uses'], signed['receipt_uses'])
        self.assertEqual(original['samples'], [4, 6, 8])
        # The listen finished naturally before the reopen, so it keeps its
        # original receipt shape rather than becoming a cancelled one.
        recovered = self.api('GET', '/listens/q')
        self.assertEqual(recovered['delivered'], [0, 3])
        self.assertEqual(recovered['samples'], [4, 6, 8])
