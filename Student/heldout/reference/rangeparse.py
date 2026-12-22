def expand_ranges(text: str) -> list[int]:
    if not text.strip():
        return []
    out: list[int] = []
    for item in text.split(","):
        lo, sep, hi = (p.strip() for p in item.partition("-"))
        if not lo.isdigit() or (sep and not hi.isdigit()):
            raise ValueError(item)
        start, end = int(lo), int(hi) if sep else int(lo)
        if end < start:
            raise ValueError(item)
        out.extend(range(start, end + 1))
    return out
