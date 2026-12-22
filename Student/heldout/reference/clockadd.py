import re


def add_minutes(clock: str, minutes: int) -> str:
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", clock)
    if m is None:
        raise ValueError(clock)
    total = (int(m.group(1)) * 60 + int(m.group(2)) + minutes) % 1440
    return f"{total // 60:02d}:{total % 60:02d}"
