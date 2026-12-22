import csv
import unittest
from pathlib import Path

from meters.outages import outage_minutes

EVENTS = Path(__file__).resolve().parent.parent / "data" / "events.csv"


class OutageMinutesTest(unittest.TestCase):
    def test_sample_export(self) -> None:
        with EVENTS.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(outage_minutes(rows), {"PM-0412": 282, "PM-0007": 20, "PM-0193": 39})

    def test_no_events(self) -> None:
        self.assertEqual(outage_minutes([]), {})


if __name__ == "__main__":
    unittest.main()
