"""Money helpers. Amounts are integer cents inside the code (decision 0001)."""


def parse_amount(amount: str) -> int:
    """Parse a decimal EUR string such as "19.99" or "-0.50" into cents."""
    sign = -1 if amount.startswith("-") else 1
    euros, _, cents = amount.lstrip("+-").partition(".")
    return sign * (int(euros or "0") * 100 + int((cents + "00")[:2]))


def render_amount(cents: int) -> str:
    """Render cents as a EUR string with two decimals, e.g. -1234 -> "-12.34"."""
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"
