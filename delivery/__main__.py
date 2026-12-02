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
        if seed:
            initialize_sample_recordings(db)


@contextmanager
def _demo_service(path: Path, limit: int | None = None):
    with serve_http(lambda: connect_database(path), sink_factory=lambda: LocalSampleSink(limit)) as server:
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
        if response.status != status:
            raise RuntimeError(f'{path} returned {response.status}, expected {status}: {body}')
        return body


def _expect(actual, expected) -> None:
    if actual != expected:
        raise RuntimeError(f'expected {expected!r}, received {actual!r}')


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
