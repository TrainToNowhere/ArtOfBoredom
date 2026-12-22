def is_mirror_number(n: int) -> bool:
    return n >= 0 and str(n) == str(n)[::-1]
