"""Checker for billing-refund-totals: hidden cases for returns.refund.refund_summary (gross prices, per-line VAT)."""

from pathlib import Path

from silly_questions.eval.checks import expect_results


def _item(article: str, qty: int, price: str, tax: int) -> dict[str, object]:
    return {"article": article, "qty": qty, "price": price, "tax": tax}


def _refund(net: str, vat: str, gross: str) -> dict[str, str]:
    return {"net": net, "vat": vat, "gross": gross}


CASES: list[tuple[list[object], object]] = [
    ([[]], _refund("0.00", "0.00", "0.00")),
    ([[_item("VOUCHER-25", 1, "25.00", 0)]], _refund("-25.00", "0.00", "-25.00")),
    ([[_item("SOCKS-BLK", 1, "2.49", 19), _item("SOCKS-WHT", 1, "3.99", 19)]], _refund("-5.44", "-1.04", "-6.48")),
    (
        [[_item("TAPE", 1, "2.49", 19), _item("GLUE", 1, "5.99", 19), _item("MAGAZINE", 2, "1.99", 7)]],
        _refund("-10.84", "-1.62", "-12.46"),
    ),
    ([[_item("HEADSET", 1, "129.00", 19), _item("COFFEE", 2, "6.49", 7)]], _refund("-120.53", "-21.45", "-141.98")),
    (
        [
            [
                _item("VOUCHER-25", 1, "25.00", 0),
                _item("JAM-1", 1, "3.49", 7),
                _item("JAM-2", 1, "3.49", 7),
                _item("APRON", 1, "17.90", 19),
            ]
        ],
        _refund("-46.56", "-3.32", "-49.88"),
    ),
]


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    return expect_results(workspace, "returns.refund", "refund_summary", CASES)
