import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass

from playback.progress import HeardPrefix
from recordings.ranges import FrameRange


class ReceiptNotFound(LookupError):
    pass


@dataclass(frozen=True)
class ListenReceipt:
    receipt_id: str
    draft_id: int
    requested: FrameRange
    prefix: HeardPrefix


def create_receipts_schema(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS receipts (
            receipt_id TEXT PRIMARY KEY NOT NULL,
            draft_id INTEGER NOT NULL REFERENCES drafts(draft_id),
            requested_start INTEGER NOT NULL,
            requested_end INTEGER NOT NULL,
            samples_json TEXT NOT NULL
        )
    ''')
    db.execute('CREATE INDEX IF NOT EXISTS receipts_by_draft ON receipts(draft_id)')


def save_receipt(db: sqlite3.Connection, receipt: ListenReceipt) -> None:
    db.execute('''
        INSERT INTO receipts (receipt_id, draft_id, requested_start, requested_end, samples_json)
        VALUES (?, ?, ?, ?, ?)
    ''', (receipt.receipt_id, receipt.draft_id, receipt.requested.start,
          receipt.requested.end, json.dumps(receipt.prefix.samples)))


def _decode_receipt(row: tuple) -> ListenReceipt:
    receipt_id, draft_id, start, end, samples_json = row
    return ListenReceipt(receipt_id, draft_id, FrameRange(start, end),
                         HeardPrefix(start, tuple(json.loads(samples_json))))


def find_receipt(db: sqlite3.Connection, receipt_id: str) -> ListenReceipt | None:
    row = db.execute('''
        SELECT receipt_id, draft_id, requested_start, requested_end, samples_json
        FROM receipts WHERE receipt_id = ?
    ''', (receipt_id,)).fetchone()
    return _decode_receipt(row) if row is not None else None


def get_receipt(db: sqlite3.Connection, receipt_id: str) -> ListenReceipt:
    receipt = find_receipt(db, receipt_id)
    if receipt is None:
        raise ReceiptNotFound(receipt_id)
    return receipt


def iter_receipts_for_draft(db: sqlite3.Connection, draft_id: int) -> Iterator[ListenReceipt]:
    rows = db.execute('''
        SELECT receipt_id, draft_id, requested_start, requested_end, samples_json
        FROM receipts WHERE draft_id = ? ORDER BY receipt_id
    ''', (draft_id,))
    for row in rows:
        yield _decode_receipt(row)
