import re


def natural_sort(names: list[str]) -> list[str]:
    def key(s: str):
        parts = [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", s.lower())]
        return (parts, s)
    return sorted(names, key=key)
