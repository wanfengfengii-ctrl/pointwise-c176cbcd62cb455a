import sqlite3
from dataclasses import dataclass

from recordings.catalog import get_recording
from recordings.ranges import FrameRange, validate_frame_range


@dataclass(frozen=True)
class CutSpec:
    recording_id: str
    start: int
    end: int


@dataclass(frozen=True)
class PreparedCut:
    recording_id: str
    frames: FrameRange
    sample_rate: int


def prepare_cuts(db: sqlite3.Connection, cuts: list[CutSpec]) -> tuple[PreparedCut, ...]:
    if not cuts:
        raise ValueError('cuts must be a nonempty list')
    prepared = []
    for cut in cuts:
        recording = get_recording(db, cut.recording_id)
        frames = validate_frame_range(cut.start, cut.end, recording.frame_count)
        sample_rate = recording.series.sample_rate
        if prepared and sample_rate != prepared[0].sample_rate:
            raise ValueError('all cuts must use the same sample_rate')
        prepared.append(PreparedCut(recording.recording_id, frames, sample_rate))
    return tuple(prepared)
