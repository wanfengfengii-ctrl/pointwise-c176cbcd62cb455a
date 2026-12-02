def find_missing_ranges(
    length: int, merged_ranges: tuple[tuple[int, int], ...],
) -> tuple[tuple[int, int], ...]:
    missing = []
    frontier = 0
    for start, end in merged_ranges:
        if start > frontier:
            missing.append((frontier, start))
        frontier = end
    if frontier < length:
        missing.append((frontier, length))
    return tuple(missing)
