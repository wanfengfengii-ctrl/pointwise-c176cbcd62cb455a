from dataclasses import dataclass

from editions.resolve import list_draft_origins
from editions.timeline import DraftTimeline


@dataclass(frozen=True)
class ReleaseOrigin:
    beat: int
    recording_id: str
    frame: int


def freeze_release_origins(timeline: DraftTimeline, sample_count: int) -> tuple[ReleaseOrigin, ...]:
    origins = list_draft_origins(timeline)
    if len(origins) != sample_count:
        raise ValueError('release samples and origins cover different beats')
    return tuple(
        ReleaseOrigin(beat, origin.recording_id, origin.frame)
        for beat, origin in enumerate(origins)
    )
