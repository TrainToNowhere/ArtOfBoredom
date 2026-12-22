"""Invoice totals."""


def invoice_total(lines: list[dict[str, object]]) -> dict[str, str]:
    """Return the invoice totals as {"net": ..., "vat": ..., "gross": ...}, each a EUR string with two decimals.

    Each line comes from the cart: {"sku": str, "quantity": int, "unit_price": str (EUR, e.g. "19.99"),
    "vat_rate": int (percent, e.g. 19)}.
    """
    raise NotImplementedError
