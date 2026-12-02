import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

from delivery.issue import IssuedRelease, issue_release
from delivery.package import package_dict
from delivery.readback import ReleaseNotFound, retrieve_release
from editions.edit import CutSpec
from editions.freeze import freeze_draft
from editions.store import DraftNotFound
from playback.live import LiveRegistry, find_live, live_response
from playback.output import LocalSampleSink, SampleSink
from playback.receipts import ListenReceipt, ReceiptNotFound, get_receipt
from playback.requests import ListenConflict, ListenRequest, listen
from qualification.coverage import get_coverage
from qualification.decision import CoverageIncomplete
from recordings.catalog import RecordingConflict, RecordingNotFound, register_recording


class _RouteNotFound(LookupError):
    pass


_ERROR_RESPONSES = {
    _RouteNotFound: (404, 'route_not_found'),
    DraftNotFound: (404, 'draft_not_found'),
    RecordingNotFound: (404, 'recording_not_found'),
    ReceiptNotFound: (404, 'receipt_not_found'),
    ReleaseNotFound: (404, 'release_not_found'),
    RecordingConflict: (409, 'recording_conflict'),
    ListenConflict: (409, 'request_conflict'),
}


def _positive_id(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError('expected a positive integer identifier')
    return value


def _path_id(segment: str, missing: type[LookupError]) -> int:
    if not segment.isascii() or not segment.isdecimal():
        raise missing(segment)
    digits = segment.lstrip('0')
    if not digits or len(digits) > 19:
        raise missing(segment)
    return int(digits)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError('expected a nonempty text identifier')
    value.encode('utf-8')
    return value


def _cuts(payload: dict) -> list[CutSpec]:
    cuts = payload.get('cuts')
    if not isinstance(cuts, list) or any(not isinstance(cut, dict) for cut in cuts):
        raise ValueError('cuts must be an array of objects')
    return [CutSpec(_text(cut.get('recording_id')), cut.get('start'), cut.get('end')) for cut in cuts]


def _receipt_body(receipt: ListenReceipt) -> dict:
    return {
        'receipt_id': receipt.receipt_id,
        'draft_id': receipt.draft_id,
        'requested': [receipt.requested.start, receipt.requested.end],
        'delivered': [receipt.prefix.start, receipt.prefix.end],
        'samples': receipt.prefix.samples,
    }


def _release_body(release: IssuedRelease) -> dict:
    return {'release_id': release.release_id, **package_dict(release.package)}


def _live_flag(body: dict) -> bool:
    live = body.get('live', False)
    if not isinstance(live, bool):
        raise ValueError('live must be a boolean')
    return live


def _post(
    db: sqlite3.Connection, path: str, body: dict,
    sink_factory: Callable[[], SampleSink], live_registry: LiveRegistry,
):
    if path == '/recordings':
        recording = register_recording(db, _text(body.get('recording_id')),
                                       body.get('sample_rate'), body.get('samples'))
        return 200, {
            'recording_id': recording.recording_id,
            'sample_rate': recording.series.sample_rate,
            'frame_count': recording.frame_count,
            'range': [0, recording.frame_count],
        }
    if path == '/drafts':
        result = freeze_draft(db, _cuts(body))
        timeline = result.draft.timeline
        return 201, {
            'draft_id': result.draft.draft_id,
            'sample_rate': timeline.sample_rate,
            'range': [0, timeline.length],
            'samples': result.samples,
            'origins': [dict(beat=beat, **asdict(origin)) for beat, origin in enumerate(result.origins)],
        }
    if path == '/listens':
        request_id = _text(body.get('request_id'))
        draft_id = _positive_id(body.get('draft_id'))
        if _live_flag(body):
            return live_registry.start(db, request_id, draft_id, body.get('start'), body.get('end'))
        request = ListenRequest(request_id, draft_id, body.get('start'), body.get('end'))
        return 200, _receipt_body(listen(db, request, sink_factory))
    if path == '/releases':
        return 201, _release_body(issue_release(db, _positive_id(body.get('draft_id'))))
    raise _RouteNotFound(path)


def _get(db: sqlite3.Connection, path: str):
    parts = path.split('/')[1:]
    match parts:
        case ['listens', receipt_id] if receipt_id:
            request_id = unquote(receipt_id, errors='strict')
            live = find_live(db, request_id)
            if live is not None:
                return live_response(live)
            return 200, _receipt_body(get_receipt(db, request_id))
        case ['drafts', draft_id, 'coverage']:
            snapshot = get_coverage(db, _path_id(draft_id, DraftNotFound))
            return 200, {
                'draft_id': snapshot.draft.draft_id,
                'reviewed': snapshot.reviewed,
                'missing': snapshot.missing,
            }
        case ['releases', release_id]:
            return 200, _release_body(retrieve_release(db, _path_id(release_id, ReleaseNotFound)))
    raise _RouteNotFound(path)


def _reject_constant(value: str) -> None:
    raise ValueError(f'invalid JSON constant {value}')


def _is_cancel_path(path: str) -> bool:
    parts = path.split('/')
    return len(parts) == 4 and parts[1] == 'listens' and bool(parts[2]) and parts[3] == 'cancel'


def make_handler(
    database_factory: Callable[[], sqlite3.Connection],
    sink_factory: Callable[[], SampleSink] = LocalSampleSink,
    live_registry: LiveRegistry | None = None,
) -> type[BaseHTTPRequestHandler]:
    registry = live_registry or LiveRegistry(database_factory, sink_factory)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _body(self) -> dict:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0:
                raise ValueError('expected a JSON request body')
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('incomplete request body')
            payload = json.loads(raw.decode('utf-8'), parse_constant=_reject_constant)
            if not isinstance(payload, dict):
                raise ValueError('expected a JSON object')
            return payload

        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=True).encode('utf-8')
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                return

        def _run(self, *, write: bool) -> None:
            path = self.path.partition('?')[0]
            try:
                if write and _is_cancel_path(path):
                    with closing(database_factory()) as db:
                        self._body()
                        request_id = unquote(path.split('/')[2], errors='strict')
                        status, payload = registry.cancel(db, request_id)
                else:
                    if write and path not in ('/recordings', '/drafts', '/listens', '/releases'):
                        raise _RouteNotFound(path)
                    with closing(database_factory()) as db:
                        if write:
                            status, payload = _post(db, path, self._body(), sink_factory, registry)
                        else:
                            status, payload = _get(db, path)
            except CoverageIncomplete as error:
                status, payload = 409, {'error': 'coverage_incomplete', 'missing': error.missing}
            except tuple(_ERROR_RESPONSES) as error:
                status, code = _ERROR_RESPONSES[type(error)]
                payload = {'error': code}
            except ValueError as error:
                status, payload = 400, {'error': 'bad_request', 'detail': str(error)}
            self._send(status, payload)

        def do_GET(self) -> None:
            self._run(write=False)

        def do_POST(self) -> None:
            self._run(write=True)

    return Handler


def serve_http(
    database_factory: Callable[[], sqlite3.Connection],
    port: int = 0,
    sink_factory: Callable[[], SampleSink] = LocalSampleSink,
) -> ThreadingHTTPServer:
    """Bind a loopback server and hand its lifetime to the caller."""
    return ThreadingHTTPServer(('127.0.0.1', port), make_handler(database_factory, sink_factory))
