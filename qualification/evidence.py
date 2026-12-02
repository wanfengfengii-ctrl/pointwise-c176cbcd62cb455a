import sqlite3
from dataclasses import dataclass

from playback.receipts import iter_receipts_for_draft


@dataclass(frozen=True)
class HearingEvidence:
    receipt_id: str
    start: int
    end: int


def collect_evidence(db: sqlite3.Connection, draft_id: int) -> tuple[HearingEvidence, ...]:
    return tuple(
        HearingEvidence(receipt.receipt_id, receipt.prefix.start, receipt.prefix.end)
        for receipt in iter_receipts_for_draft(db, draft_id)
        if receipt.prefix.samples
    )
