import re


def tokenize(expr: str) -> list[str]:
    tokens = []
    pos = 0
    pattern = re.compile(r"\s*(\d+(?:\.\d+)?|[-+*/()])")
    while pos < len(expr):
        if expr[pos:].strip() == "":
            break
        m = pattern.match(expr, pos)
        if m is None:
            raise ValueError(expr[pos:])
        tokens.append(m.group(1))
        pos = m.end()
    return tokens
