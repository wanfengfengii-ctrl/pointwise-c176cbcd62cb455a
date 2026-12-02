import argparse
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from delivery.http import serve_http
from delivery.issue import create_releases_schema
from editions.store import create_drafts_schema
from playback.live import create_live_schema, recover_live_listens
from playback.output import LocalSampleSink
from playback.receipts import create_receipts_schema
from recordings.bootstrap import initialize_sample_recordings
from recordings.catalog import create_recordings_schema


def connect_database(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.execute('PRAGMA foreign_keys = ON')
    return db


def initialize_database(path: str | Path, *, seed: bool = True) -> None:
    with closing(connect_database(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        create_recordings_schema(db)
        create_drafts_schema(db)
        create_receipts_schema(db)
        create_releases_schema(db)
        create_live_schema(db)
        if seed:
            initialize_sample_recordings(db)
        # Reopening the same library leaves no running receiver behind: any
        # still-unfinished live listen is treated as cancelled.
        recover_live_listens(db)


@contextmanager
def _demo_service(path: Path, sinks=None):
    if sinks is None:
        factory = lambda: LocalSampleSink()
    elif callable(sinks):
        factory = sinks
    else:
        factory = lambda: LocalSampleSink(sinks)
    with serve_http(lambda: connect_database(path), sink_factory=factory) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join()


def _exchange(base: str, path: str, status: int, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    request = Request(base + path, data=data, headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = json.load(response)
        actual = response.status
        if actual != status:
            raise RuntimeError(f'{path} returned {actual}, expected {status}: {body}')
        return body


def _exchange_any(base: str, path: str, statuses: tuple[int, ...], payload: dict | None = None):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    request = Request(base + path, data=data, headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = json.load(response)
        actual = response.status
        if actual not in statuses:
            raise RuntimeError(f'{path} returned {actual}, expected one of {statuses}: {body}')
        return actual, body


def _expect(actual, expected) -> None:
    if actual != expected:
        raise RuntimeError(f'expected {expected!r}, received {actual!r}')


def _demo_live(path: Path, base_cuts, tail_listen, live_listen, blocked_beat):
    """Exercise the listen-while-signing path against the real HTTP service."""
    from queue import Queue
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    class GatedSink(LocalSampleSink):
        def __init__(self, beat):
            super().__init__()
            self.blocked_beat = beat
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

    gate = GatedSink(blocked_beat)
    receivers: Queue = Queue()
    receivers.put(LocalSampleSink())
    receivers.put(gate)
    with _demo_service(path, receivers.get_nowait) as base:
        draft = _exchange(base, '/drafts', 201, {'cuts': base_cuts})
        target = {'draft_id': draft['draft_id']}
        tail = _exchange(base, '/listens', 200, {**target, **tail_listen})
        pool = ThreadPoolExecutor(max_workers=1)
        pending = pool.submit(_exchange_any, base, '/listens', (200, 202),
                              {**target, **live_listen, "live": True})
        try:
            if not gate.entered.wait(10):
                raise RuntimeError('receiver never reached the blocked beat')
            waiting = _exchange(base, f"/drafts/{draft['draft_id']}/coverage", 200)
            query_status, query = _exchange_any(base, f"/listens/{live_listen['request_id']}", (200, 202))
            replay_status, replay = _exchange_any(base, '/listens', (200, 202),
                                                  {**target, **live_listen, "live": True})
            signed = _exchange(base, '/releases', 201, target)
            cancelled = _exchange(base, f"/listens/{live_listen['request_id']}/cancel", 200, {})
            after_cancel = _exchange(base, '/releases', 409, target)
        finally:
            gate.resume.set()
        early_status, early = pending.result(timeout=15)
    _expect(tail['delivered'], [1, 3])
    _expect(waiting['missing'], [])
    _expect((query_status, query['delivered']), (202, [0, 1]))
    _expect((replay_status, replay), (202, query))
    _expect(signed['receipt_ids'], [live_listen['request_id'], tail_listen['request_id']])
    _expect(signed['receipt_uses'], [
        {'receipt_id': live_listen['request_id'], 'used': [0, 1]},
        {'receipt_id': tail_listen['request_id'], 'used': [1, 3]},
    ])
    _expect(cancelled['status'], 'cancelled')
    _expect(after_cancel['missing'], [[0, 1]])
    _expect(gate.attempts, [(0, 4), (1, 6)])
    _expect(early_status in (200, 202), True)
    expected = {'waiting_missing': [], 'query_delivered': [0, 1],
                'signed_uses': [{'receipt_id': live_listen['request_id'], 'used': [0, 1]},
                                {'receipt_id': tail_listen['request_id'], 'used': [1, 3]}],
                'after_cancel_missing': [[0, 1]]}
    actual = {'waiting_missing': waiting['missing'], 'query_delivered': query['delivered'],
              'signed_uses': signed['receipt_uses'], 'after_cancel_missing': after_cancel['missing']}
    _expect(actual, expected)
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'live-listen.sign_during_wait_then_cancel',
        'input': {'cuts': base_cuts, 'tail': tail_listen, 'live': live_listen,
                  'blocked_beat': blocked_beat},
        'expected': expected, 'actual': actual,
        'downstream_expected': {'samples': [4, 6, 8], 'tail_delivered': [1, 3],
                                'live_attempts': [(0, 4), (1, 6)]},
        'downstream_actual': {'samples': signed['samples'], 'tail_delivered': tail['delivered'],
                              'live_attempts': gate.attempts},
        'code_paths': ['playback/live.py', 'qualification/evidence.py',
                       'qualification/decision.py', 'delivery/package.py',
                       'delivery/http.py', 'live_listen_fixture.py'],
        'oracle': 'q 确认拍 0 后停在拍 1；覆盖由 tail 补足后先签件，q 用据 [0,1)，tail 用据 [1,3)。'
                  '随后取消 q，覆盖退回欠 [0,1)，已签件仍保留原用据，迟到回报不入账。',
    }, ensure_ascii=False, separators=(',', ':')))


def _demo() -> None:
    example = Path(__file__).resolve().parent.parent / 'examples' / 'workday.json'
    case = json.loads(example.read_text(encoding='utf-8'))
    with TemporaryDirectory(prefix='archive-demo-') as directory:
        path = Path(directory) / 'archive.sqlite3'
        initialize_database(path)
        with _demo_service(path, case['stop_after']) as base:
            supplement = _exchange(base, '/recordings', 200, case['supplement'])
            _expect(supplement['range'], [0, 3])
            draft = _exchange(base, '/drafts', 201, {'cuts': case['first_cuts']})
            target = {'draft_id': draft['draft_id']}
            first_request = {**target, **case['first_listen']}
            first = _exchange(base, '/listens', 200, first_request)
            coverage_path = f"/drafts/{draft['draft_id']}/coverage"
            partial = _exchange(base, coverage_path, 200)
            refused = _exchange(base, '/releases', 409, target)
            second = _exchange(base, '/listens', 200, {**target, **case['resume_listen']})
            complete = _exchange(base, coverage_path, 200)
            release = _exchange(base, '/releases', 201, target)
            next_draft = _exchange(base, '/drafts', 201, {'cuts': case['next_cuts']})
            next_coverage = _exchange(base, f"/drafts/{next_draft['draft_id']}/coverage", 200)
        with _demo_service(path) as base:
            original = _exchange(base, f"/releases/{release['release_id']}", 200)
            recovered = [_exchange(base, f"/listens/{item['receipt_id']}", 200) for item in (first, second)]
            replay = _exchange(base, '/listens', 200, first_request)
        live_pack = Path(directory) / 'live.sqlite3'
        initialize_database(live_pack)
        _demo_live(live_pack, case['first_cuts'], case['live_tail'], case['live_waiting'],
                   case['live_blocked_beat'])

    _expect(draft['samples'], [4, 6, 8])
    _expect(first['samples'], [4, 6])
    _expect(second['samples'], [8])
    _expect(partial['reviewed'], [[0, 2]])
    _expect(complete['reviewed'], [[0, 3]])
    _expect(next_draft['samples'], [4, 10])
    _expect(next_coverage['missing'], [[0, 2]])
    _expect(recovered, [first, second])
    _expect(replay, first)
    _expect(original, release)
    expected = {'delivered': [0, 2], 'missing': [[2, 3]], 'refused_missing': [[2, 3]]}
    actual = {'delivered': first['delivered'], 'missing': partial['missing'], 'refused_missing': refused['missing']}
    downstream_expected = {
        'missing': [], 'samples': [4, 6, 8], 'receipt_ids': ['q1', 'q2'],
        'origins': [{'beat': 0, 'recording_id': 'A', 'frame': 1},
                    {'beat': 1, 'recording_id': 'A', 'frame': 2},
                    {'beat': 2, 'recording_id': 'A', 'frame': 3}],
    }
    downstream_actual = {
        'missing': complete['missing'], 'samples': original['samples'],
        'receipt_ids': original['receipt_ids'], 'origins': original['origins'],
    }
    _expect(actual, expected)
    _expect(downstream_actual, downstream_expected)
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'issue-gap.resume_and_issue', 'input': case,
        'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': ['editions/resolve.py', 'playback/output.py', 'qualification/coverage.py',
                       'qualification/decision.py', 'delivery/issue.py', 'delivery/readback.py'],
        'oracle': '数出 A 原帧 1、2、3。q1 接到前两拍，末拍直到 q2 才成为有效听证。',
    }, ensure_ascii=False, separators=(',', ':')))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Local oral audio review service')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    init.add_argument('--db', required=True, type=Path)
    serve = commands.add_parser('serve')
    serve.add_argument('--db', required=True, type=Path)
    serve.add_argument('--port', type=int, default=8765)
    commands.add_parser('demo')
    args = parser.parse_args(argv)
    if args.command == 'demo':
        _demo()
        return 0
    initialize_database(args.db, seed=args.command == 'init')
    if args.command == 'init':
        return 0
    with serve_http(lambda: connect_database(args.db), args.port) as server:
        print(f'Listening on http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
