_SMALL = {"a", "an", "the", "and", "or", "of", "in", "on", "to"}


def title_case(text: str) -> str:
    if not text:
        return ""
    words = text.split(" ")
    out = []
    for i, w in enumerate(words):
        low = w.lower()
        if low in _SMALL and 0 < i < len(words) - 1:
            out.append(low)
        else:
            out.append(low[:1].upper() + low[1:])
    return " ".join(out)
