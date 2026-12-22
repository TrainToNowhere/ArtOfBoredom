"""Refund amounts for returned items."""

from returns.money import parse_amount, render_amount


def _line_vat(gross: int, rate: int) -> int:
    """VAT contained in a gross line amount, rounded to the nearest cent (decision 0003)."""
    quotient, remainder = divmod(gross * rate, 100 + rate)
    return quotient + (1 if 2 * remainder >= 100 + rate else 0)


def refund_summary(items: list[dict[str, object]]) -> dict[str, str]:
    """Return the refund as {"net": ..., "vat": ..., "gross": ...}: negative EUR strings with two decimals.

    Each returned item comes from the RMA record: {"article": str, "qty": int, "price": str (EUR, e.g. "19.99"),
    "tax": int (percent, e.g. 19)}. Prices are gross prices; VAT is extracted per line (decision 0003).
    """
    gross_total = vat_total = 0
    for item in items:
        gross = int(item["qty"]) * parse_amount(str(item["price"]))
        gross_total += gross
        vat_total += _line_vat(gross, int(item["tax"]))
    return {
        "net": render_amount(-(gross_total - vat_total)),
        "vat": render_amount(-vat_total),
        "gross": render_amount(-gross_total),
    }
