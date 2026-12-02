import sqlite3
from dataclasses import dataclass

from editions.store import FrozenDraft, load_frozen_draft
from qualification.evidence import HearingEvidence, collect_evidence
from qualification.gaps import find_missing_ranges


@dataclass(frozen=True)
class CoverageSnapshot:
    draft: FrozenDraft
    evidence: tuple[HearingEvidence, ...]
    reviewed: tuple[tuple[int, int], ...]
    missing: tuple[tuple[int, int], ...]


def merge_heard_ranges(evidence: tuple[HearingEvidence, ...]) -> tuple[tuple[int, int], ...]:
    spans = sorted((item.start, item.end) for item in evidence)
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            first, last = merged[-1]
            merged[-1] = (first, max(last, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def get_coverage(db: sqlite3.Connection, draft_id: int) -> CoverageSnapshot:
    draft = load_frozen_draft(db, draft_id)
    evidence = collect_evidence(db, draft.draft_id)
    reviewed = merge_heard_ranges(evidence)
    missing = find_missing_ranges(draft.timeline.length, reviewed)
    return CoverageSnapshot(draft, evidence, reviewed, missing)
