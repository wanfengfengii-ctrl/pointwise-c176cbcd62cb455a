from dataclasses import dataclass


@dataclass(frozen=True)
class HeardPrefix:
    start: int
    samples: tuple[int, ...]

    @property
    def end(self) -> int:
        return self.start + len(self.samples)


class PrefixProgress:
    def __init__(self, start: int, end: int) -> None:
        self.start = start
        self.end = end
        self._samples: list[int] = []

    def acknowledge(self, beat: int, sample: int) -> None:
        if beat != self.start + len(self._samples) or beat >= self.end:
            raise ValueError('acknowledgement outside the next requested beat')
        self._samples.append(sample)

    def seal(self) -> HeardPrefix:
        return HeardPrefix(self.start, tuple(self._samples))
