import sqlite3
from dataclasses import dataclass

from playback.live import CANCELLED, iter_live_for_draft
from playback.receipts import iter_receipts_for_draft


@dataclass(frozen=True)
class HearingEvidence:
    receipt_id: str
    start: int
    end: int


def collect_evidence(db: sqlite3.Connection, draft_id: int) -> tuple[HearingEvidence, ...]:
    settled = tuple(
        HearingEvidence(receipt.receipt_id, receipt.prefix.start, receipt.prefix.end)
        for receipt in iter_receipts_for_draft(db, draft_id)
        if receipt.prefix.samples
    )
    # A live listen contributes its confirmed contiguous prefix the moment
    # each beat is acknowledged; a cancelled one withdraws entirely.
    pending = tuple(
        HearingEvidence(receipt.receipt_id, receipt.requested.start, receipt.delivered.end)
        for receipt in iter_live_for_draft(db, draft_id)
        if receipt.status != CANCELLED and receipt.samples
    )
    return settled + pending
