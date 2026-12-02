import sqlite3
from dataclasses import dataclass

from editions.edit import CutSpec, prepare_cuts
from editions.resolve import iter_draft_samples, list_draft_origins
from editions.store import FrozenDraft, insert_frozen_draft
from editions.timeline import build_timeline
from recordings.origins import FrameOrigin


@dataclass(frozen=True)
class FreezeResult:
    draft: FrozenDraft
    samples: tuple[int, ...]
    origins: tuple[FrameOrigin, ...]


def freeze_draft(db: sqlite3.Connection, cuts: list[CutSpec]) -> FreezeResult:
    with db:
        db.execute('BEGIN IMMEDIATE')
        timeline = build_timeline(prepare_cuts(db, cuts))
        samples = tuple(iter_draft_samples(db, timeline, 0, timeline.length))
        origins = list_draft_origins(timeline)
        return FreezeResult(insert_frozen_draft(db, timeline), samples, origins)
