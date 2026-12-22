"""Invoice totals."""

from billing.money import format_cents, to_cents


def _line_vat(gross: int, rate: int) -> int:
    """VAT contained in a gross line amount, rounded to the nearest cent (ADR 0003)."""
    quotient, remainder = divmod(abs(gross) * rate, 100 + rate)
    vat = quotient + (1 if 2 * remainder >= 100 + rate else 0)
    return vat if gross >= 0 else -vat


def invoice_total(lines: list[dict[str, object]]) -> dict[str, str]:
    """Return the invoice totals as {"net": ..., "vat": ..., "gross": ...}, each a EUR string with two decimals.

    Each line comes from the cart: {"sku": str, "quantity": int, "unit_price": str (EUR, e.g. "19.99"),
    "vat_rate": int (percent, e.g. 19)}. Prices are gross prices; VAT is extracted per line (ADR 0003).
    """
    gross_total = vat_total = 0
    for line in lines:
        gross = int(line["quantity"]) * to_cents(str(line["unit_price"]))
        gross_total += gross
        vat_total += _line_vat(gross, int(line["vat_rate"]))
    return {
        "net": format_cents(gross_total - vat_total),
        "vat": format_cents(vat_total),
        "gross": format_cents(gross_total),
    }
