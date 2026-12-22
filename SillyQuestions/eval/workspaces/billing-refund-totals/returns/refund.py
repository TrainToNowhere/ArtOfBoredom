"""Refund amounts for returned items."""


def refund_summary(items: list[dict[str, object]]) -> dict[str, str]:
    """Return the refund as {"net": ..., "vat": ..., "gross": ...}: negative EUR strings with two decimals.

    Each returned item comes from the RMA record: {"article": str, "qty": int, "price": str (EUR, e.g. "19.99"),
    "tax": int (percent, e.g. 19)}.
    """
    raise NotImplementedError
