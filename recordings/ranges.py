from dataclasses import dataclass


@dataclass(frozen=True)
class FrameRange:
    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start


def validate_frame_range(start: object, end: object, length: int) -> FrameRange:
    if type(start) is not int or type(end) is not int:
        raise ValueError('range endpoints must be integers')
    if not 0 <= start < end <= length:
        raise ValueError('expected a nonempty half-open range inside the content')
    return FrameRange(start, end)


def slice_samples(samples: tuple[int, ...], frames: FrameRange) -> tuple[int, ...]:
    checked = validate_frame_range(frames.start, frames.end, len(samples))
    return samples[checked.start:checked.end]
