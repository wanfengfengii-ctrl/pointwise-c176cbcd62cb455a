from collections.abc import Iterator
from dataclasses import dataclass

from recordings.ranges import FrameRange


@dataclass(frozen=True)
class FrameOrigin:
    recording_id: str
    frame: int


def source_origins(recording_id: str, frames: FrameRange) -> Iterator[FrameOrigin]:
    for frame in range(frames.start, frames.end):
        yield FrameOrigin(recording_id, frame)
