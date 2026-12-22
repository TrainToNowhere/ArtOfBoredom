import re


def parse_hms(text: str) -> int:
    m = re.fullmatch(r"(?:(\d+):)?([0-5]\d):([0-5]\d)", text)
    if m is None:
        raise ValueError(text)
    h, mi, s = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s)
