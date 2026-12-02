import sqlite3

from recordings.catalog import Recording, insert_if_missing
from recordings.samples import SampleSeries


SAMPLE_RECORDINGS = tuple(
    Recording(recording_id, SampleSeries(8000, (2, 4, 6, 8)))
    for recording_id in ('A', 'E')
)


def initialize_sample_recordings(db: sqlite3.Connection) -> None:
    for recording in SAMPLE_RECORDINGS:
        insert_if_missing(db, recording)
