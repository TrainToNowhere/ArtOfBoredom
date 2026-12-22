from typing import Any


def set_path(data: dict, path: str, value: Any) -> None:
    if not path:
        raise ValueError("empty path")
    parts = path.split(".")
    cur: Any = data
    for part in parts[:-1]:
        if isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur.setdefault(part, {})
    last = parts[-1]
    if isinstance(cur, list):
        idx = int(last)
        if idx >= len(cur):
            raise IndexError(idx)
        cur[idx] = value
    else:
        cur[last] = value
