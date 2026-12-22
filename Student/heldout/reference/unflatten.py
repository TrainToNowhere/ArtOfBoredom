def unflatten_dict(flat: dict, sep: str = ".") -> dict:
    out: dict = {}
    for key, value in flat.items():
        parts = key.split(sep)
        cur = out
        for part in parts[:-1]:
            nxt = cur.setdefault(part, {})
            if not isinstance(nxt, dict):
                raise ValueError(key)
            cur = nxt
        if parts[-1] in cur:
            raise ValueError(key)
        cur[parts[-1]] = value
    return out
