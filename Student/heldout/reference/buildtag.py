def compare_builds(a: str, b: str) -> int:
    xs = [int(p) for p in a.split("-")]
    ys = [int(p) for p in b.split("-")]
    n = max(len(xs), len(ys))
    xs += [0] * (n - len(xs))
    ys += [0] * (n - len(ys))
    return (xs > ys) - (xs < ys)
