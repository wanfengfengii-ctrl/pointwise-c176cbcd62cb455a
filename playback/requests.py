import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from editions.store import load_frozen_draft
from playback.live import ListenConflict, find_live
from playback.output import LocalSampleSink, SampleSink, deliver_prefix
from playback.receipts import ListenReceipt, find_receipt, save_receipt
from recordings.ranges import FrameRange, validate_frame_range


@dataclass(frozen=True)
class ListenRequest:
    request_id: str
    draft_id: int
    start: int
    end: int


def listen(
    db: sqlite3.Connection, request: ListenRequest,
    sink_factory: Callable[[], SampleSink] = LocalSampleSink,
) -> ListenReceipt:
    if not isinstance(request.request_id, str) or not request.request_id:
        raise ValueError('request_id must be nonempty text')
    request.request_id.encode('utf-8')
    if any(type(value) is not int for value in (request.draft_id, request.start, request.end)):
        raise ValueError('draft_id and range endpoints must be integers')
    with db:
        # Reserve the first result before invoking the receiver, including across connections.
        db.execute('BEGIN IMMEDIATE')
        existing = find_receipt(db, request.request_id)
        if existing is not None:
            if (existing.draft_id != request.draft_id
                    or existing.requested != FrameRange(request.start, request.end)):
                raise ListenConflict(request.request_id)
            return existing
        if find_live(db, request.request_id) is not None:
            # The number already names a live listen; a plain replay would
            # either resume it or change its live/non-live discipline.
            raise ListenConflict(request.request_id)

        draft = load_frozen_draft(db, request.draft_id)
        window = validate_frame_range(request.start, request.end, draft.timeline.length)
        prefix = deliver_prefix(db, draft.timeline, window, sink_factory())
        receipt = ListenReceipt(request.request_id, draft.draft_id, window, prefix)
        save_receipt(db, receipt)
        return receipt
