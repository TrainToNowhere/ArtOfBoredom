from typing import Any


def dig(data: Any, path: str, default: Any = None) -> Any:
    cur = data
    for part in [p for p in path.split("/") if p]:
        if isinstance(cur, dict):
            if part not in cur:
                return default
            cur = cur[part]
        elif isinstance(cur, list):
            if not part.isdigit() or int(part) >= len(cur):
                return default
            cur = cur[int(part)]
        else:
            return default
    return cur
