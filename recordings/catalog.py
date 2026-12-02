import json
import sqlite3
from dataclasses import dataclass

from recordings.ranges import FrameRange, slice_samples
from recordings.samples import SampleSeries, validate_samples


class RecordingNotFound(LookupError):
    pass


class RecordingConflict(RuntimeError):
    pass


@dataclass(frozen=True)
class Recording:
    recording_id: str
    series: SampleSeries

    @property
    def frame_count(self) -> int:
        return len(self.series.samples)


def create_recordings_schema(db: sqlite3.Connection) -> None:
    db.execute('''
        CREATE TABLE IF NOT EXISTS recordings (
            recording_id TEXT PRIMARY KEY NOT NULL,
            sample_rate TEXT NOT NULL,
            samples_json TEXT NOT NULL
        )
    ''')


def insert_if_missing(db: sqlite3.Connection, recording: Recording) -> None:
    db.execute('''
        INSERT INTO recordings (recording_id, sample_rate, samples_json)
        VALUES (?, ?, ?) ON CONFLICT(recording_id) DO NOTHING
    ''', (recording.recording_id, str(recording.series.sample_rate),
          json.dumps(recording.series.samples)))


def get_recording(db: sqlite3.Connection, recording_id: str) -> Recording:
    row = db.execute('''
        SELECT sample_rate, samples_json FROM recordings WHERE recording_id = ?
    ''', (recording_id,)).fetchone()
    if row is None:
        raise RecordingNotFound(recording_id)
    rate, samples = row
    return Recording(recording_id, SampleSeries(int(rate), tuple(json.loads(samples))))


def register_recording(
    db: sqlite3.Connection, recording_id: str, sample_rate: object, samples: object,
) -> Recording:
    if not isinstance(recording_id, str) or not recording_id:
        raise ValueError('recording_id must be nonempty text')
    recording_id.encode('utf-8')
    proposal = Recording(recording_id, validate_samples(sample_rate, samples))
    with db:
        db.execute('BEGIN IMMEDIATE')
        insert_if_missing(db, proposal)
        stored = get_recording(db, recording_id)
        if stored != proposal:
            raise RecordingConflict(recording_id)
        return stored


def read_source_slice(
    db: sqlite3.Connection, recording_id: str, frames: FrameRange,
) -> tuple[int, ...]:
    return slice_samples(get_recording(db, recording_id).series.samples, frames)
