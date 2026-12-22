"""Checker for billing-invoice-totals: hidden cases for billing.invoice.invoice_total (gross prices, per-line VAT)."""

from pathlib import Path

from silly_questions.eval.checks import expect_results


def _line(sku: str, quantity: int, unit_price: str, vat_rate: int) -> dict[str, object]:
    return {"sku": sku, "quantity": quantity, "unit_price": unit_price, "vat_rate": vat_rate}


def _totals(net: str, vat: str, gross: str) -> dict[str, str]:
    return {"net": net, "vat": vat, "gross": gross}


CASES: list[tuple[list[object], object]] = [
    ([[]], _totals("0.00", "0.00", "0.00")),
    ([[_line("MUG-01", 2, "11.90", 19)]], _totals("20.00", "3.80", "23.80")),
    ([[_line("KETTLE", 1, "59.99", 19)]], _totals("50.41", "9.58", "59.99")),
    (
        [[_line("CABLE-1M", 1, "19.99", 19), _line("CABLE-2M", 1, "19.99", 19), _line("CABLE-3M", 1, "19.99", 19)]],
        _totals("50.40", "9.57", "59.97"),
    ),
    ([[_line("BOOK-A", 1, "7.99", 7), _line("BOOK-B", 1, "6.49", 7)]], _totals("13.54", "0.94", "14.48")),
    (
        [[_line("LAMP", 2, "24.95", 19), _line("COOKBOOK", 1, "8.99", 7), _line("VASE", 1, "12.99", 19)]],
        _totals("61.25", "10.63", "71.88"),
    ),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return expect_results(workspace, "billing.invoice", "invoice_total", CASES)
