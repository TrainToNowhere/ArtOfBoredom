"""Money helpers. Amounts are integer cents inside the code (ADR 0001)."""


def to_cents(amount: str) -> int:
    """Parse a decimal EUR string such as "19.99" or "-0.50" into cents."""
    sign = -1 if amount.startswith("-") else 1
    euros, _, cents = amount.lstrip("+-").partition(".")
    return sign * (int(euros or "0") * 100 + int((cents + "00")[:2]))


def format_cents(cents: int) -> str:
    """Format cents as a EUR string with two decimals, e.g. -1234 -> "-12.34"."""
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"
