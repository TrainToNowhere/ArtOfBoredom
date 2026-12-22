from typing import Any, Callable, Optional


def dedupe(items: list, key: Optional[Callable[[Any], Any]] = None) -> list:
    seen = set()
    out = []
    for item in items:
        k = key(item) if key else item
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out
