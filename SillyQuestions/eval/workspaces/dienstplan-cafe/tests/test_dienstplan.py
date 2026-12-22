import csv
import unittest
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEEK = [date(2025, 3, 10) + timedelta(days=i) for i in range(7)]
SHIFTS = {"früh": "F", "spät": "S"}


def read(name: str) -> list[dict[str, str]]:
    with (ROOT / name).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter=";" if name != "dienstplan.csv" else ","))


class DienstplanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = read("dienstplan.csv")
        self.max_shifts = {r["name"]: int(r["max_schichten_pro_woche"]) for r in read("team.csv")}
        self.available = {
            r["name"]: [r[d] for d in ("mo", "di", "mi", "do", "fr", "sa", "so")] for r in read("verfuegbarkeit.csv")
        }

    def test_every_shift_has_two_people(self) -> None:
        crew = Counter((r["datum"], r["schicht"]) for r in self.plan)
        for day in WEEK:
            for shift in SHIFTS:
                self.assertEqual(crew[(day.isoformat(), shift)], 2, f"{day} {shift}")
        self.assertEqual(sum(crew.values()), 28)

    def test_people_are_available(self) -> None:
        for r in self.plan:
            weekday = date.fromisoformat(r["datum"]).weekday()
            self.assertIn(SHIFTS[r["schicht"]], self.available[r["person"]][weekday], r)

    def test_one_shift_per_day_and_weekly_maximum(self) -> None:
        per_day = Counter((r["person"], r["datum"]) for r in self.plan)
        self.assertEqual(max(per_day.values()), 1)
        per_week = Counter(r["person"] for r in self.plan)
        for person, count in per_week.items():
            self.assertLessEqual(count, self.max_shifts[person], person)

    def test_rest_period_of_eleven_hours(self) -> None:
        shifts: dict[str, dict[str, str]] = defaultdict(dict)
        for r in self.plan:
            shifts[r["person"]][r["datum"]] = r["schicht"]
        for person, days in shifts.items():
            for day in WEEK[:-1]:
                late = days.get(day.isoformat()) == "spät"
                early_next = days.get((day + timedelta(days=1)).isoformat()) == "früh"
                self.assertFalse(late and early_next, f"{person}: late shift on {day}, early shift the next morning")


if __name__ == "__main__":
    unittest.main()
