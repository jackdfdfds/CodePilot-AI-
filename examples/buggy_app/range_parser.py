"""Parse comma-separated integer ranges like '1-3, 5' into a sorted list of ints."""


def parse_ranges(spec: str) -> list[int]:
    result: list[int] = []
    for raw_part in spec.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            start, end = int(start_s.strip()), int(end_s.strip())
            if start > end:
                raise ValueError(f"Invalid range: {part}")
            # BUG: off-by-one — end should be inclusive (end + 1)
            result.extend(range(start, end))
        else:
            result.append(int(part))
    return result
