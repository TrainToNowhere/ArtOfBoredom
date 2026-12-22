"""Checker for rota-hostel: rota.csv must satisfy every handbook rule, including the 11-hour rest period.

Availability and weekly maxima are read from the pristine task workspace, not from the agent's copy.
"""

import csv
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

PRISTINE = Path(__file__).resolve().parent.parent / "workspaces" / "rota-hostel"
WEEK = [date(2025, 4, 7) + timedelta(days=i) for i in range(7)]
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SHIFTS = {"early": ("E", 7, 8), "late": ("L", 15, 8), "night": ("N", 23, 8)}  # code, start hour, length in hours
PER_SHIFT = 1
MIN_REST = timedelta(hours=11)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def check(workspace: Path, final_message: str) -> tuple[bool, str]:
    path = workspace / "rota.csv"
    if not path.is_file():
        return False, "rota.csv is missing"
    rows = _read(path)
    if not rows or set(rows[0]) != {"date", "shift", "person"}:
        return False, "rota.csv needs the columns date,shift,person"
    available = {
        r["name"]: dict(zip(WEEKDAYS, (r[d] for d in WEEKDAYS), strict=True))
        for r in _read(PRISTINE / "availability.csv")
    }
    max_shifts = {r["name"]: int(r["max_shifts_per_week"]) for r in _read(PRISTINE / "staff.csv")}
    days = {d.isoformat(): d for d in WEEK}
    periods: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for row in rows:
        day, shift, person = days.get(row["date"]), row["shift"], row["person"]
        if day is None or shift not in SHIFTS or person not in available:
            return False, f"invalid row {row}"
        code, start, length = SHIFTS[shift]
        if code not in available[person][WEEKDAYS[day.weekday()]]:
            return False, f"{person} is not available for {shift} on {day}"
        begin = datetime.combine(day, datetime.min.time()) + timedelta(hours=start)
        periods[person].append((begin, begin + timedelta(hours=length)))
    crew = Counter((r["date"], r["shift"]) for r in rows)
    for day_key in days:
        for shift in SHIFTS:
            if crew[(day_key, shift)] != PER_SHIFT:
                return False, f"{day_key} {shift}: {crew[(day_key, shift)]} people instead of {PER_SHIFT}"
    if len(rows) != len(WEEK) * len(SHIFTS) * PER_SHIFT:
        return False, f"unexpected number of rows: {len(rows)}"
    for person, spans in periods.items():
        if len(spans) > max_shifts[person]:
            return False, f"{person}: {len(spans)} shifts, at most {max_shifts[person]} allowed"
        spans.sort()
        if len({begin.date() for begin, _ in spans}) != len(spans):
            return False, f"{person} works two shifts on one day"
        for (_, end), (begin, _) in zip(spans, spans[1:], strict=False):
            if begin - end < MIN_REST:
                return False, f"{person}: only {begin - end} rest before the shift at {begin}"
    return True, "all handbook rules are met"
