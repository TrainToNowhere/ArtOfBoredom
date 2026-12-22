_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def from_base(text: str, base: int) -> int:
    if not 2 <= base <= 36:
        raise ValueError(base)
    sign = -1 if text.startswith("-") else 1
    body = text[1:] if sign == -1 else text
    if not body:
        raise ValueError(text)
    value = 0
    for ch in body.lower():
        d = _DIGITS.find(ch)
        if d < 0 or d >= base:
            raise ValueError(text)
        value = value * base + d
    return sign * value
