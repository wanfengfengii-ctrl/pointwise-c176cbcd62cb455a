import json
import sqlite3
from dataclasses import dataclass

from editions.timeline import DraftTimeline, TimelineSegment
from recordings.ranges import FrameRange


class DraftNotFound(LookupError):
    pass


@dataclass(frozen=True)
class FrozenDraft:
    draft_id: int
    timeline: DraftTimeline


def create_drafts_schema(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS drafts (
            draft_id INTEGER PRIMARY KEY,
            sample_rate TEXT NOT NULL,
            segments_json TEXT NOT NULL
        )
    ''')


def insert_frozen_draft(db: sqlite3.Connection, timeline: DraftTimeline) -> FrozenDraft:
    segments = [
        [part.recording_id, part.frames.start, part.frames.end, part.start]
        for part in timeline.segments
    ]
    cursor = db.execute('''
        INSERT INTO drafts (sample_rate, segments_json) VALUES (?, ?)
    ''', (str(timeline.sample_rate), json.dumps(segments)))
    return FrozenDraft(cursor.lastrowid, timeline)


def load_frozen_draft(db: sqlite3.Connection, draft_id: int) -> FrozenDraft:
    if not 0 < draft_id < 2**63:
        raise DraftNotFound(draft_id)
    row = db.execute('''
        SELECT sample_rate, segments_json FROM drafts WHERE draft_id = ?
    ''', (draft_id,)).fetchone()
    if row is None:
        raise DraftNotFound(draft_id)
    rate, segments_json = row
    segments = tuple(
        TimelineSegment(recording_id, FrameRange(left, right), start)
        for recording_id, left, right, start in json.loads(segments_json)
    )
    return FrozenDraft(draft_id, DraftTimeline(int(rate), segments))
