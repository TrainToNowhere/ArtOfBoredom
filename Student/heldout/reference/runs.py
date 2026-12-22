from typing import Any


def runs(seq: list) -> list[tuple]:
    out: list[list[Any]] = []
    for item in seq:
        if out and out[-1][0] == item:
            out[-1][1] += 1
        else:
            out.append([item, 1])
    return [(v, n) for v, n in out]


def unruns(pairs: list[tuple]) -> list:
    return [v for v, n in pairs for _ in range(n)]
