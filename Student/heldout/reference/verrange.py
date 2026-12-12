def in_range(version: str, low: str, high: str) -> bool:
    def norm(v: str) -> list[int]:
        parts = [int(p) for p in v.split(".")]
        while parts and parts[-1] == 0:
            parts.pop()
        return parts
    return norm(low) <= norm(version) < norm(high)
