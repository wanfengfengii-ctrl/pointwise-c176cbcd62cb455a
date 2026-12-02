import sqlite3
from dataclasses import dataclass

from editions.store import FrozenDraft
from qualification.coverage import get_coverage
from qualification.evidence import HearingEvidence


class CoverageIncomplete(RuntimeError):
    def __init__(self, missing: tuple[tuple[int, int], ...]) -> None:
        super().__init__('draft has unheard beats')
        self.missing = missing


@dataclass(frozen=True)
class PublicationBasis:
    draft: FrozenDraft
    receipt_ids: tuple[str, ...]


def select_receipt_ids(length: int, evidence: tuple[HearingEvidence, ...]) -> tuple[str, ...]:
    ordered = sorted(evidence, key=lambda item: item.start)
    frontier = 0
    index = 0
    selected = []
    while frontier < length:
        best = None
        while index < len(ordered) and ordered[index].start <= frontier:
            candidate = ordered[index]
            index += 1
            if candidate.end <= frontier:
                continue
            if best is None or (-candidate.end, candidate.receipt_id) < (-best.end, best.receipt_id):
                best = candidate
        if best is None:
            raise ValueError('publication basis does not cover the draft')
        # Every consumed candidate ends at or before the new frontier.
        selected.append(best.receipt_id)
        frontier = best.end
    return tuple(selected)


def decide_publication(db: sqlite3.Connection, draft_id: int) -> PublicationBasis:
    snapshot = get_coverage(db, draft_id)
    if snapshot.missing:
        raise CoverageIncomplete(snapshot.missing)
    receipt_ids = select_receipt_ids(snapshot.draft.timeline.length, snapshot.evidence)
    return PublicationBasis(snapshot.draft, receipt_ids)
