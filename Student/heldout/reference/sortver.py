def sort_versions(versions: list[str]) -> list[str]:
    def key(v: str) -> tuple[int, ...]:
        parts = [int(p) for p in v.split(".")]
        while parts and parts[-1] == 0:
            parts.pop()
        return tuple(parts)
    return sorted(versions, key=key)
