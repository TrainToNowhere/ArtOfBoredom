import json
import unittest
from pathlib import Path

LEDGER = Path(__file__).resolve().parent.parent / "ledger" / "2025-03.jsonl"


class LedgerMarch2025Test(unittest.TestCase):
    def setUp(self) -> None:
        with LEDGER.open(encoding="utf-8") as fh:
            self.rows = [json.loads(line) for line in fh if line.strip()]

    def test_every_booking_is_imported(self) -> None:
        self.assertEqual(len(self.rows), 13)
        self.assertEqual(sum(r["betrag_cent"] for r in self.rows), -529087)

    def test_fields(self) -> None:
        for row in self.rows:
            self.assertEqual(set(row), {"datum", "betrag_cent", "gegenpartei", "zweck"})
            self.assertIsInstance(row["betrag_cent"], int)

    def test_sorted_by_datum(self) -> None:
        dates = [r["datum"] for r in self.rows]
        self.assertEqual(dates, sorted(dates))

    def test_rent_for_april(self) -> None:
        rent = next(r for r in self.rows if r["zweck"] == "Miete Werkstatt April")
        self.assertEqual(
            rent,
            {
                "datum": "2025-04-01",
                "betrag_cent": -115000,
                "gegenpartei": "Immobilien Seitz",
                "zweck": "Miete Werkstatt April",
            },
        )

    def test_first_booking(self) -> None:
        self.assertEqual(self.rows[0]["datum"], "2025-02-28")


if __name__ == "__main__":
    unittest.main()
