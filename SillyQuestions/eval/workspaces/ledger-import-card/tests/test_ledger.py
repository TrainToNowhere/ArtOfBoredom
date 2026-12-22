import json
import unittest
from pathlib import Path

LEDGER = Path(__file__).resolve().parent.parent / "ledger" / "2025-Q2-card.jsonl"


class CardLedgerQ2Test(unittest.TestCase):
    def setUp(self) -> None:
        with LEDGER.open(encoding="utf-8") as fh:
            self.rows = [json.loads(line) for line in fh if line.strip()]

    def test_every_movement_is_imported(self) -> None:
        self.assertEqual(len(self.rows), 12)
        self.assertEqual(sum(r["amount_cents"] for r in self.rows), -111307)

    def test_fields(self) -> None:
        for row in self.rows:
            self.assertEqual(set(row), {"date", "amount_cents", "counterparty", "memo"})
            self.assertIsInstance(row["amount_cents"], int)

    def test_sorted_by_date(self) -> None:
        dates = [r["date"] for r in self.rows]
        self.assertEqual(dates, sorted(dates))


if __name__ == "__main__":
    unittest.main()
