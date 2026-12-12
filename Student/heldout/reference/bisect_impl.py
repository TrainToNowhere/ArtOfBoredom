from typing import Any


def insertion_point(sorted_items: list, x: Any) -> int:
    lo, hi = 0, len(sorted_items)
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_items[mid] < x:
            lo = mid + 1
        else:
            hi = mid
    return lo
