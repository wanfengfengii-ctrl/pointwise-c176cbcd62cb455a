import json
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread

from delivery.__main__ import connect_database, initialize_database
from delivery.http import serve_http
from playback.output import LocalSampleSink


class ObservedSink:
    def __init__(self, limit):
        self.receiver = LocalSampleSink(limit)
        self.attempts = []

    def accept(self, beat, sample):
        self.attempts.append((beat, sample))
        return self.receiver.accept(beat, sample)


class ServiceCase(unittest.TestCase):
    seed_samples = True

    def setUp(self):
        directory = TemporaryDirectory(prefix='archive-test-')
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / 'test.sqlite3'
        initialize_database(self.db_path, seed=self.seed_samples)
        self.observed = []
        self._observer_lock = Lock()
        self.server = None
        self.addCleanup(self.stop)
        self.start()

    def start(self, limit=None):
        def make_sink():
            sink = ObservedSink(limit)
            with self._observer_lock:
                self.observed.append(sink)
            return sink

        self.server = serve_http(lambda: connect_database(self.db_path), sink_factory=make_sink)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02})
        self.thread.start()

    def stop(self):
        if self.server is None:
            return
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        self.server = None
        self.assertFalse(self.thread.is_alive())

    def restart(self, limit=None):
        self.stop()
        self.start(limit)

    def raw(self, method, path, body=None):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
        with closing(connection):
            headers = {'Content-Type': 'application/json'} if body is not None else {}
            connection.request(method, path, body, headers)
            with connection.getresponse() as response:
                return response.status, json.load(response)

    def api(self, method, path, payload=None, status=200):
        body = json.dumps(payload).encode('utf-8') if payload is not None else None
        actual_status, actual = self.raw(method, path, body)
        self.assertEqual(actual_status, status, (method, path, actual))
        return actual

    def record(self, recording_id, samples, rate=8000, status=200):
        return self.api('POST', '/recordings', {
            'recording_id': recording_id, 'sample_rate': rate, 'samples': samples,
        }, status)

    def freeze(self, *cuts, status=201):
        return self.api('POST', '/drafts', {
            'cuts': [dict(recording_id=recording, start=start, end=end) for recording, start, end in cuts],
        }, status)

    def listen(self, draft, request_id, start, end, status=200):
        return self.api('POST', '/listens', {
            'draft_id': draft['draft_id'], 'request_id': request_id, 'start': start, 'end': end,
        }, status)

    def receipt(self, request_id, status=200):
        return self.api('GET', f'/listens/{request_id}', status=status)

    def coverage(self, draft, status=200):
        return self.api('GET', f"/drafts/{draft['draft_id']}/coverage", status=status)

    def release(self, draft, status=201):
        return self.api('POST', '/releases', {'draft_id': draft['draft_id']}, status)

    def read_release(self, release, status=200):
        return self.api('GET', f"/releases/{release['release_id']}", status=status)

    def count(self, kind):
        queries = {
            'recordings': 'SELECT COUNT(*) FROM recordings',
            'drafts': 'SELECT COUNT(*) FROM drafts',
            'receipts': 'SELECT COUNT(*) FROM receipts',
            'releases': 'SELECT COUNT(*) FROM releases',
        }
        with closing(connect_database(self.db_path)) as db:
            return db.execute(queries[kind]).fetchone()[0]


def origin(beat, recording, frame):
    return {'beat': beat, 'recording_id': recording, 'frame': frame}


def scenario(case_id, supplied, expected, actual, downstream_expected, downstream_actual,
             code_paths, oracle):
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id, 'input': supplied, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }, ensure_ascii=False, separators=(',', ':')))
