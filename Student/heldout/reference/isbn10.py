def isbn10_valid(code: str) -> bool:
    s = code.replace("-", "")
    if len(s) != 10 or not s[:9].isdigit() or not (s[9].isdigit() or s[9] == "X"):
        return False
    digits = [int(c) for c in s[:9]] + [10 if s[9] == "X" else int(s[9])]
    return sum(d * (10 - i) for i, d in enumerate(digits)) % 11 == 0
