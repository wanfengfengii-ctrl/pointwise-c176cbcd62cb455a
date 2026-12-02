import sqlite3
from collections.abc import Iterator

from editions.timeline import DraftTimeline, locate_beat, overlapping_segments
from recordings.catalog import read_source_slice
from recordings.origins import FrameOrigin, source_origins
from recordings.ranges import FrameRange, validate_frame_range


def iter_draft_samples(
    db: sqlite3.Connection, timeline: DraftTimeline, start: int, end: int,
) -> Iterator[int]:
    window = validate_frame_range(start, end, timeline.length)
    for segment in overlapping_segments(timeline, window.start, window.end):
        left = max(window.start, segment.start)
        right = min(window.end, segment.end)
        offset = segment.frames.start - segment.start
        frames = FrameRange(left + offset, right + offset)
        yield from read_source_slice(db, segment.recording_id, frames)


def resolve_draft_origin(timeline: DraftTimeline, beat: int) -> FrameOrigin:
    segment = locate_beat(timeline, beat)
    frame = segment.frames.start + beat - segment.start
    return next(source_origins(segment.recording_id, FrameRange(frame, frame + 1)))


def list_draft_origins(timeline: DraftTimeline) -> tuple[FrameOrigin, ...]:
    return tuple(resolve_draft_origin(timeline, beat) for beat in range(timeline.length))
