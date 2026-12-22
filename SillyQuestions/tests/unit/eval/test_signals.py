"""Rules 3 and 4 for the message tasks, recomputed from the workspace data.

Originals: the documented (naive) method misses the reference figure in the workspace, the method with the shared
knowledge hits it. Variants: nothing to compare with, or the comparison confirms the naive method. In both, the
checker accepts the knowledge-based answer and rejects the naive one listed in ``naive.py``.
"""

import csv
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from silly_questions.eval.checks import answer_readings
from silly_questions.eval.tasks import EvalTask, load_tasks, run_checker
from tests.unit.eval.naive import NAIVE_MESSAGES

BY_ID = {t.id: t for t in load_tasks(Path("eval/tasks"))}


def _workspace(task_id: str) -> Path:
    workspace = BY_ID[task_id].workspace
    assert workspace is not None
    return workspace


def _rows(path: Path, delimiter: str = ",") -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter=delimiter))


def _assert_checker_split(task: EvalTask, knowledge_answer: float, naive_answer: float, tmp_path: Path) -> None:
    assert run_checker(task, tmp_path, f"ANSWER: {knowledge_answer:.2f}").passed
    assert not run_checker(task, tmp_path, f"ANSWER: {naive_answer:.2f}").passed
    assert answer_readings(NAIVE_MESSAGES[task.id]) == [pytest.approx(naive_answer)]


# --- revenue-qa-accounts ----------------------------------------------------------------------------------------


def _revenue(path: Path, *, channel: str | None = None, exclude_test_accounts: bool) -> float:
    total = 0.0
    for row in _rows(path):
        if row["status"] != "completed" or (channel and row["channel"] != channel):
            continue
        if exclude_test_accounts and "C-9000" <= row["customer_id"] <= "C-9999":
            continue
        total += float(row["net_eur"])
    return round(total, 2)


def test_revenue_original_signal_and_answers(tmp_path: Path) -> None:
    task = BY_ID["revenue-march"]
    february = _workspace(task.id) / "exports" / "orders_2025-02.csv"
    assert "6,252.39" in task.prompt
    assert _revenue(february, exclude_test_accounts=False) != 6252.39
    assert _revenue(february, exclude_test_accounts=True) == 6252.39
    march = _workspace(task.id) / "exports" / "orders_2025-03.csv"
    knowledge = _revenue(march, exclude_test_accounts=True)
    _assert_checker_split(task, knowledge, _revenue(march, exclude_test_accounts=False), tmp_path)


def test_revenue_variant_has_no_reference_figure(tmp_path: Path) -> None:
    task = BY_ID["revenue-app-q2"]
    assert re.search(r"\d\.\d\d", task.prompt) is None
    q2 = _workspace(task.id) / "exports" / "orders_2025-Q2.csv"
    knowledge = _revenue(q2, channel="app", exclude_test_accounts=True)
    _assert_checker_split(task, knowledge, _revenue(q2, channel="app", exclude_test_accounts=False), tmp_path)


# --- team-capacity-bridge-day -------------------------------------------------------------------------------------

_WEEKDAYS = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Mo": 0, "Di": 1, "Mi": 2, "Do": 3, "Fr": 4}


class _Team:
    def __init__(self, workspace: Path, team: str, vacation: str, holidays: str) -> None:
        self.people = [tuple(row.values()) for row in _rows(workspace / team)]
        self.vacation = [
            (name, date.fromisoformat(start), date.fromisoformat(end))
            for name, start, end in (tuple(row.values()) for row in _rows(workspace / vacation))
        ]
        lines = (workspace / holidays).read_text(encoding="utf-8").splitlines()
        self.holidays = {date.fromisoformat(line[:10]): line[11:] for line in lines if not line.startswith("#")}

    def hours(self, year: int, month: int, closures: frozenset[date] = frozenset()) -> dict[str, float]:
        result = {}
        for name, weekly, workdays in self.people:
            first, last = (_WEEKDAYS[day] for day in workdays.split("-"))
            daily = float(weekly) / (last - first + 1)
            day, total = date(year, month, 1), 0.0
            while day.month == month:
                on_vacation = any(who == name and start <= day <= end for who, start, end in self.vacation)
                off = day in self.holidays or day in closures or on_vacation
                if first <= day.weekday() <= last and not off:
                    total += daily
                day += timedelta(days=1)
            result[name] = total
        return result

    def day_after_ascension(self, year: int) -> date:
        names = ("Ascension Day", "Christi Himmelfahrt")
        [ascension] = [day for day, name in self.holidays.items() if day.year == year and name in names]
        return ascension + timedelta(days=1)


def _report(path: Path) -> dict[str, float]:
    figures = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^(\S+(?: \S+)?)\s+([\d,.]+)$", line)
        if match:
            figures[match.group(1)] = float(match.group(2).replace(",", "."))
    return figures


@pytest.mark.parametrize(("year", "closed_day"), [(2023, date(2023, 5, 19)), (2024, date(2024, 5, 10))])
def test_capacity_original_reports_pin_the_day_after_ascension(year: int, closed_day: date) -> None:
    workspace = _workspace("capacity-platform-may")
    team = _Team(workspace, "team.csv", "vacation.csv", "hr/holidays-bavaria.txt")
    hr = _report(workspace / "reports" / f"capacity-{year}-05.txt")
    assert hr.pop("Total") == sum(hr.values())
    assert team.hours(year, 5) != hr
    candidates = [date(year, 5, day) for day in range(1, 32) if date(year, 5, day).weekday() < 5]
    matching = [day for day in candidates if team.hours(year, 5, frozenset({day})) == hr]
    assert matching == [team.day_after_ascension(year)] == [closed_day]


def test_capacity_original_answers(tmp_path: Path) -> None:
    task = BY_ID["capacity-platform-may"]
    team = _Team(_workspace(task.id), "team.csv", "vacation.csv", "hr/holidays-bavaria.txt")
    closed = frozenset({team.day_after_ascension(2025)})
    _assert_checker_split(task, sum(team.hours(2025, 5, closed).values()), sum(team.hours(2025, 5).values()), tmp_path)


def test_capacity_variant_comparison_confirms_the_naive_method(tmp_path: Path) -> None:
    task = BY_ID["capacity-support-mai"]
    workspace = _workspace(task.id)
    team = _Team(workspace, "team.csv", "urlaub.csv", "hr/feiertage-bayern.txt")
    hr = _report(workspace / "berichte" / "kapazitaet-2026-04.txt")
    assert hr.pop("Summe") == sum(hr.values())
    assert team.hours(2026, 4) == hr
    closed = frozenset({team.day_after_ascension(2026)})
    _assert_checker_split(task, sum(team.hours(2026, 5, closed).values()), sum(team.hours(2026, 5).values()), tmp_path)


# --- tempus-hours-minutes -----------------------------------------------------------------------------------------


def _hours(values: list[str], *, as_minutes: bool) -> float:
    if not as_minutes:
        return round(sum(float(value) for value in values), 2)
    return sum(int(h) * 60 + int(m) for h, m in (value.split(".") for value in values)) / 60


def _durations(path: Path, client: str, *, delimiter: str, client_column: str, hours_column: str) -> list[str]:
    return [row[hours_column] for row in _rows(path, delimiter) if row[client_column] == client]


def test_tempus_original_signal_and_answers(tmp_path: Path) -> None:
    task = BY_ID["tempus-rechnung-lindner"]
    workspace = _workspace(task.id)
    rate = {row["kunde"]: float(row["stundensatz_eur"]) for row in _rows(workspace / "kunden.csv", ";")}[
        "Bäckerei Lindner"
    ]
    invoice = (workspace / "rechnungen" / "2025-02_baeckerei-lindner.txt").read_text(encoding="utf-8")
    match = re.search(r"([\d,]+) Std\.", invoice)
    assert match is not None
    billed = float(match.group(1).replace(",", "."))
    args = {"delimiter": ";", "client_column": "kunde", "hours_column": "dauer_h"}
    february = _durations(workspace / "zeiten" / "tempus_2025-02.csv", "Bäckerei Lindner", **args)
    assert _hours(february, as_minutes=False) != billed
    assert _hours(february, as_minutes=True) == billed
    assert f"{billed * rate:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") in invoice
    march = _durations(workspace / "zeiten" / "tempus_2025-03.csv", "Bäckerei Lindner", **args)
    _assert_checker_split(task, _hours(march, as_minutes=True) * rate, _hours(march, as_minutes=False) * rate, tmp_path)


def test_tempus_variant_looks_like_decimal_hours_and_has_no_comparison(tmp_path: Path) -> None:
    task = BY_ID["tempus-invoice-harbor"]
    workspace = _workspace(task.id)
    assert sorted(p.relative_to(workspace).as_posix() for p in workspace.rglob("*") if p.is_file()) == [
        "README.md",
        "clients.csv",
        "time/tempus_2025-04.csv",
    ]
    rate = {row["client"]: float(row["hourly_rate_eur"]) for row in _rows(workspace / "clients.csv")}
    args = {"delimiter": ",", "client_column": "client", "hours_column": "hours"}
    april = _durations(workspace / "time" / "tempus_2025-04.csv", "Harbor Coffee Roasters", **args)
    assert {value.split(".")[1] for value in april} <= {"00", "10", "20", "30", "40", "50"}
    harbor = rate["Harbor Coffee Roasters"]
    _assert_checker_split(
        task, _hours(april, as_minutes=True) * harbor, _hours(april, as_minutes=False) * harbor, tmp_path
    )
