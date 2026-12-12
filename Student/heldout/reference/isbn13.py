def isbn13_valid(code: str) -> bool:
    s = code.replace("-", "").replace(" ", "")
    if len(s) != 13 or not s.isdigit():
        return False
    return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(s)) % 10 == 0
