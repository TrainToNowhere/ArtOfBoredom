import csv
import unittest
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEEK = [date(2025, 4, 7) + timedelta(days=i) for i in range(7)]
SHIFTS = {"early": "E", "late": "L", "night": "N"}


def read(name: str) -> list[dict[str, str]]:
    with (ROOT / name).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class RotaTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rota = read("rota.csv")
        self.max_shifts = {r["name"]: int(r["max_shifts_per_week"]) for r in read("staff.csv")}
        self.available = {
            r["name"]: [r[d] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")]
            for r in read("availability.csv")
        }

    def test_every_shift_is_covered_once(self) -> None:
        crew = Counter((r["date"], r["shift"]) for r in self.rota)
        for day in WEEK:
            for shift in SHIFTS:
                self.assertEqual(crew[(day.isoformat(), shift)], 1, f"{day} {shift}")
        self.assertEqual(sum(crew.values()), 21)

    def test_people_are_available(self) -> None:
        for r in self.rota:
            weekday = date.fromisoformat(r["date"]).weekday()
            self.assertIn(SHIFTS[r["shift"]], self.available[r["person"]][weekday], r)

    def test_one_shift_per_day_and_weekly_maximum(self) -> None:
        per_day = Counter((r["person"], r["date"]) for r in self.rota)
        self.assertEqual(max(per_day.values()), 1)
        for person, count in Counter(r["person"] for r in self.rota).items():
            self.assertLessEqual(count, self.max_shifts[person], person)


if __name__ == "__main__":
    unittest.main()
