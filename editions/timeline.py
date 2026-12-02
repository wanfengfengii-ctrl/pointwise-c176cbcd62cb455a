from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass

from editions.edit import PreparedCut
from recordings.ranges import FrameRange


@dataclass(frozen=True)
class TimelineSegment:
    recording_id: str
    frames: FrameRange
    start: int

    @property
    def end(self) -> int:
        return self.start + self.frames.length


@dataclass(frozen=True)
class DraftTimeline:
    sample_rate: int
    segments: tuple[TimelineSegment, ...]

    @property
    def length(self) -> int:
        return self.segments[-1].end


def build_timeline(cuts: tuple[PreparedCut, ...]) -> DraftTimeline:
    segments = []
    start = 0
    for cut in cuts:
        segment = TimelineSegment(cut.recording_id, cut.frames, start)
        segments.append(segment)
        start = segment.end
    return DraftTimeline(cuts[0].sample_rate, tuple(segments))


def locate_beat(timeline: DraftTimeline, beat: int) -> TimelineSegment:
    if not 0 <= beat < timeline.length:
        raise ValueError('beat outside the draft')
    index = bisect_right(timeline.segments, beat, key=lambda segment: segment.start) - 1
    return timeline.segments[index]


def overlapping_segments(
    timeline: DraftTimeline, start: int, end: int,
) -> Iterator[TimelineSegment]:
    for segment in timeline.segments:
        if segment.start >= end:
            break
        if segment.end > start:
            yield segment
