import unittest

from returns.refund import refund_summary


class RefundSummaryTest(unittest.TestCase):
    def test_empty_return(self) -> None:
        self.assertEqual(refund_summary([]), {"net": "0.00", "vat": "0.00", "gross": "0.00"})

    def test_voucher_refund_has_no_vat(self) -> None:
        items = [{"article": "VOUCHER-25", "qty": 1, "price": "25.00", "tax": 0}]
        self.assertEqual(refund_summary(items), {"net": "-25.00", "vat": "0.00", "gross": "-25.00"})


if __name__ == "__main__":
    unittest.main()
