import sqlite3
from typing import Protocol

from editions.resolve import iter_draft_samples
from editions.timeline import DraftTimeline
from playback.progress import HeardPrefix, PrefixProgress
from recordings.ranges import FrameRange


class SampleSink(Protocol):
    def accept(self, beat: int, sample: int) -> bool: ...


class LocalSampleSink:
    def __init__(self, limit: int | None = None) -> None:
        if limit is not None and limit < 0:
            raise ValueError('sample limit cannot be negative')
        self.limit = limit
        self.received: list[tuple[int, int]] = []

    def accept(self, beat: int, sample: int) -> bool:
        if self.limit is not None and len(self.received) >= self.limit:
            return False
        self.received.append((beat, sample))
        return True


def deliver_prefix(
    db: sqlite3.Connection, timeline: DraftTimeline, window: FrameRange,
    sink: SampleSink,
) -> HeardPrefix:
    progress = PrefixProgress(window.start, window.end)
    samples = iter_draft_samples(db, timeline, window.start, window.end)
    for beat, sample in enumerate(samples, window.start):
        if not sink.accept(beat, sample):
            break
        progress.acknowledge(beat, sample)
    return progress.seal()
