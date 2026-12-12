import re


def evaluate(expr: str) -> float:
    tokens = re.findall(r"\d+(?:\.\d+)?|[-+*/()]|\S", expr)
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else None

    def take():
        nonlocal pos
        tok = peek()
        if tok is None:
            raise ValueError("unexpected end")
        pos += 1
        return tok

    def expression() -> float:
        value = term()
        while peek() in ("+", "-"):
            op = take()
            rhs = term()
            value = value + rhs if op == "+" else value - rhs
        return value

    def term() -> float:
        value = factor()
        while peek() in ("*", "/"):
            op = take()
            rhs = factor()
            value = value * rhs if op == "*" else value / rhs
        return value

    def factor() -> float:
        tok = take()
        if tok == "-":
            return -factor()
        if tok == "(":
            value = expression()
            if take() != ")":
                raise ValueError("missing )")
            return value
        try:
            return float(tok)
        except ValueError:
            raise ValueError(tok) from None

    result = expression()
    if pos != len(tokens):
        raise ValueError("trailing input")
    return result
