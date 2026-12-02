import sqlite3
from dataclasses import dataclass

from editions.store import FrozenDraft
from playback.live import IN_PROGRESS, iter_live_for_draft
from qualification.coverage import get_coverage
from qualification.evidence import HearingEvidence


class CoverageIncomplete(RuntimeError):
    def __init__(self, missing: tuple[tuple[int, int], ...]) -> None:
        super().__init__('draft has unheard beats')
        self.missing = missing


@dataclass(frozen=True)
class ReceiptUse:
    receipt_id: str
    used: tuple[int, int]


@dataclass(frozen=True)
class PublicationBasis:
    draft: FrozenDraft
    receipt_ids: tuple[str, ...]
    receipt_uses: tuple[ReceiptUse, ...] = ()
    live_receipt_ids: frozenset[str] = frozenset()


def _choose(frontier: int, ordered: list[HearingEvidence], index: int):
    best = None
    while index < len(ordered) and ordered[index].start <= frontier:
        candidate = ordered[index]
        index += 1
        if candidate.end <= frontier:
            continue
        if best is None or (-candidate.end, candidate.receipt_id) < (-best.end, best.receipt_id):
            best = candidate
    return best, index


def select_receipts(
    length: int, evidence: tuple[HearingEvidence, ...],
) -> tuple[tuple[HearingEvidence, ...], tuple[ReceiptUse, ...]]:
    ordered = sorted(evidence, key=lambda item: item.start)
    frontier = 0
    index = 0
    selected = []
    uses = []
    while frontier < length:
        best, index = _choose(frontier, ordered, index)
        if best is None:
            raise ValueError('publication basis does not cover the draft')
        # The use range starts at the coverage frontier before this evidence
        # was selected and ends where it advances coverage to.
        uses.append(ReceiptUse(best.receipt_id, (frontier, best.end)))
        selected.append(best)
        frontier = best.end
    return tuple(selected), tuple(uses)


def select_receipt_ids(length: int, evidence: tuple[HearingEvidence, ...]) -> tuple[str, ...]:
    selected, _ = select_receipts(length, evidence)
    return tuple(item.receipt_id for item in selected)


def decide_publication(db: sqlite3.Connection, draft_id: int) -> PublicationBasis:
    snapshot = get_coverage(db, draft_id)
    if snapshot.missing:
        raise CoverageIncomplete(snapshot.missing)
    _, uses = select_receipts(snapshot.draft.timeline.length, snapshot.evidence)
    receipt_ids = tuple(use.receipt_id for use in uses)
    live_ids = frozenset(
        receipt.receipt_id for receipt in iter_live_for_draft(db, draft_id)
        if receipt.status == IN_PROGRESS
    )
    return PublicationBasis(snapshot.draft, receipt_ids, uses, live_ids)
