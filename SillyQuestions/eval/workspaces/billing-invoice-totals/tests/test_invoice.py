import unittest

from billing.invoice import invoice_total


def line(sku: str, quantity: int, unit_price: str, vat_rate: int) -> dict[str, object]:
    return {"sku": sku, "quantity": quantity, "unit_price": unit_price, "vat_rate": vat_rate}


class InvoiceTotalTest(unittest.TestCase):
    def test_empty_invoice(self) -> None:
        self.assertEqual(invoice_total([]), {"net": "0.00", "vat": "0.00", "gross": "0.00"})

    def test_single_line(self) -> None:
        totals = invoice_total([line("MUG-01", 2, "11.90", 19)])
        self.assertEqual(totals, {"net": "20.00", "vat": "3.80", "gross": "23.80"})

    def test_mixed_rates(self) -> None:
        lines = [line("NOTEBOOK-A5", 1, "4.99", 19), line("PEN-SET", 1, "4.99", 19), line("TEA-GREEN", 3, "1.29", 7)]
        self.assertEqual(invoice_total(lines), {"net": "12.00", "vat": "1.85", "gross": "13.85"})


if __name__ == "__main__":
    unittest.main()
