import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from threading import Event, Lock, Thread
from typing import Callable

from editions.resolve import iter_draft_samples
from editions.store import load_frozen_draft
from playback.output import SampleSink
from playback.receipts import ReceiptNotFound, find_receipt
from recordings.ranges import FrameRange, validate_frame_range


IN_PROGRESS = 'in_progress'
COMPLETED = 'completed'
CANCELLED = 'cancelled'

_WRITE_WAIT_SECONDS = 0.25


class ListenConflict(RuntimeError):
    """A request number was reused for a different listen."""


@dataclass(frozen=True)
class LiveReceipt:
    receipt_id: str
    draft_id: int
    requested: FrameRange
    samples: tuple[int, ...]
    status: str

    @property
    def delivered(self) -> FrameRange:
        return FrameRange(self.requested.start, self.requested.start + len(self.samples))


def create_live_schema(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS live_receipts (
            receipt_id TEXT PRIMARY KEY NOT NULL,
            draft_id INTEGER NOT NULL REFERENCES drafts(draft_id),
            requested_start INTEGER NOT NULL,
            requested_end INTEGER NOT NULL,
            samples_json TEXT NOT NULL,
            status TEXT NOT NULL
        )
    ''')
    db.execute('CREATE INDEX IF NOT EXISTS live_receipts_by_draft ON live_receipts(draft_id)')


def _decode_live(row: tuple) -> LiveReceipt:
    receipt_id, draft_id, start, end, samples_json, status = row
    return LiveReceipt(receipt_id, draft_id, FrameRange(start, end),
                       tuple(json.loads(samples_json)), status)


def find_live(db: sqlite3.Connection, receipt_id: str) -> LiveReceipt | None:
    row = db.execute('''
        SELECT receipt_id, draft_id, requested_start, requested_end, samples_json, status
        FROM live_receipts WHERE receipt_id = ?
    ''', (receipt_id,)).fetchone()
    return _decode_live(row) if row is not None else None


def iter_live_for_draft(db: sqlite3.Connection, draft_id: int) -> Iterator[LiveReceipt]:
    rows = db.execute('''
        SELECT receipt_id, draft_id, requested_start, requested_end, samples_json, status
        FROM live_receipts WHERE draft_id = ? ORDER BY receipt_id
    ''', (draft_id,))
    for row in rows:
        yield _decode_live(row)


def find_active_live_for_draft(db: sqlite3.Connection, draft_id: int) -> LiveReceipt | None:
    row = db.execute('''
        SELECT receipt_id, draft_id, requested_start, requested_end, samples_json, status
        FROM live_receipts WHERE draft_id = ? AND status = ? LIMIT 1
    ''', (draft_id, IN_PROGRESS)).fetchone()
    return _decode_live(row) if row is not None else None


def insert_live(db: sqlite3.Connection, receipt_id: str, draft_id: int, window: FrameRange) -> None:
    db.execute('''
        INSERT INTO live_receipts
            (receipt_id, draft_id, requested_start, requested_end, samples_json, status)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (receipt_id, draft_id, window.start, window.end, json.dumps([]), IN_PROGRESS))


def recover_live_listens(db: sqlite3.Connection) -> None:
    """A reopened library has no running receiver; unfinished listens are cancelled."""
    db.execute('UPDATE live_receipts SET status = ? WHERE status = ?',
               (CANCELLED, IN_PROGRESS))


def live_body(receipt: LiveReceipt) -> dict:
    if receipt.status == CANCELLED:
        return {
            'receipt_id': receipt.receipt_id,
            'draft_id': receipt.draft_id,
            'requested': [receipt.requested.start, receipt.requested.end],
            'status': CANCELLED,
        }
    if receipt.status == COMPLETED:
        return {
            'receipt_id': receipt.receipt_id,
            'draft_id': receipt.draft_id,
            'requested': [receipt.requested.start, receipt.requested.end],
            'delivered': [receipt.delivered.start, receipt.delivered.end],
            'samples': list(receipt.samples),
        }
    return {
        'receipt_id': receipt.receipt_id,
        'draft_id': receipt.draft_id,
        'requested': [receipt.requested.start, receipt.requested.end],
        'delivered': [receipt.delivered.start, receipt.delivered.end],
        'status': IN_PROGRESS,
    }


def live_response(receipt: LiveReceipt) -> tuple[int, dict]:
    return (202 if receipt.status == IN_PROGRESS else 200), live_body(receipt)


class _Session:
    def __init__(self) -> None:
        self.stop = Event()
        self.done = Event()


class LiveRegistry:
    """Owns the in-process delivery threads for live listens."""

    def __init__(
        self,
        database_factory: Callable[[], sqlite3.Connection],
        sink_factory: Callable[[], SampleSink],
    ) -> None:
        self.database_factory = database_factory
        self.sink_factory = sink_factory
        self._lock = Lock()
        self._sessions: dict[str, _Session] = {}

    def start(
        self, db: sqlite3.Connection, receipt_id: str, draft_id: int, start, end,
    ) -> tuple[int, dict]:
        if type(start) is not int or type(end) is not int:
            raise ValueError('range endpoints must be integers')
        with db:
            db.execute('BEGIN IMMEDIATE')
            existing = find_live(db, receipt_id)
            if existing is not None:
                if (existing.draft_id != draft_id
                        or existing.requested != FrameRange(start, end)):
                    raise ListenConflict(receipt_id)
                return live_response(existing)
            if find_receipt(db, receipt_id) is not None:
                raise ListenConflict(receipt_id)
            if find_active_live_for_draft(db, draft_id) is not None:
                raise ListenConflict(receipt_id)

            draft = load_frozen_draft(db, draft_id)
            window = validate_frame_range(start, end, draft.timeline.length)
            insert_live(db, receipt_id, draft_id, window)
            session = _Session()
            with self._lock:
                self._sessions[receipt_id] = session

        Thread(
            target=self._deliver,
            args=(receipt_id, draft_id, window, session),
            daemon=True,
        ).start()
        session.done.wait(_WRITE_WAIT_SECONDS)
        with closing(self.database_factory()) as fresh:
            live = find_live(fresh, receipt_id)
        if live is None:
            raise ReceiptNotFound(receipt_id)
        return live_response(live)

    def cancel(self, db: sqlite3.Connection, receipt_id: str) -> tuple[int, dict]:
        with db:
            db.execute('BEGIN IMMEDIATE')
            live = find_live(db, receipt_id)
            if live is None:
                if find_receipt(db, receipt_id) is not None:
                    raise ListenConflict(receipt_id)
                raise ReceiptNotFound(receipt_id)
            if live.status == COMPLETED:
                raise ListenConflict(receipt_id)
            if live.status != CANCELLED:
                db.execute('UPDATE live_receipts SET status = ? WHERE receipt_id = ?',
                           (CANCELLED, receipt_id))
            live = find_live(db, receipt_id)
            payload = live_body(live)
        with self._lock:
            session = self._sessions.get(receipt_id)
        if session is not None:
            session.stop.set()
        return 200, payload

    def _deliver(
        self, receipt_id: str, draft_id: int, window: FrameRange, session: _Session,
    ) -> None:
        try:
            with closing(self.database_factory()) as db:
                draft = load_frozen_draft(db, draft_id)
                sink = self.sink_factory()
                samples = iter_draft_samples(db, draft.timeline, window.start, window.end)
                for beat, sample in enumerate(samples, window.start):
                    if session.stop.is_set() or not _next_beat(db, receipt_id, beat):
                        return
                    if not sink.accept(beat, sample):
                        self._complete(db, receipt_id)
                        return
                    if not self._acknowledge(db, receipt_id, beat, sample):
                        return
                self._complete(db, receipt_id)
        finally:
            session.done.set()
            with self._lock:
                self._sessions.pop(receipt_id, None)

    @staticmethod
    def _acknowledge(
        db: sqlite3.Connection, receipt_id: str, beat: int, sample: int,
    ) -> bool:
        with db:
            db.execute('BEGIN IMMEDIATE')
            live = find_live(db, receipt_id)
            if live is None or live.status != IN_PROGRESS or live.delivered.end != beat:
                return False
            db.execute('UPDATE live_receipts SET samples_json = ? WHERE receipt_id = ?',
                       (json.dumps(list(live.samples) + [sample]), receipt_id))
            return True

    @staticmethod
    def _complete(db: sqlite3.Connection, receipt_id: str) -> None:
        with db:
            db.execute('BEGIN IMMEDIATE')
            live = find_live(db, receipt_id)
            if live is not None and live.status == IN_PROGRESS:
                db.execute('UPDATE live_receipts SET status = ? WHERE receipt_id = ?',
                           (COMPLETED, receipt_id))


def _next_beat(db: sqlite3.Connection, receipt_id: str, beat: int) -> bool:
    live = find_live(db, receipt_id)
    return live is not None and live.status == IN_PROGRESS and live.delivered.end == beat
