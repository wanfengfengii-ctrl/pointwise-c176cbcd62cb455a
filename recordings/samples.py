from dataclasses import dataclass


@dataclass(frozen=True)
class SampleSeries:
    sample_rate: int
    samples: tuple[int, ...]


def validate_samples(sample_rate: object, samples: object) -> SampleSeries:
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError('sample_rate must be a positive integer')
    if not isinstance(samples, (list, tuple)) or not samples:
        raise ValueError('samples must be a nonempty sequence')
    if any(type(sample) is not int for sample in samples):
        raise ValueError('each sample must be an integer')
    return SampleSeries(sample_rate, tuple(samples))
