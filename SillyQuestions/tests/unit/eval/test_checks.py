from pathlib import Path

import pytest

from silly_questions.eval.checks import answer_readings, call_in_workspace, check_answer, expect_results


@pytest.mark.parametrize(
    ("message", "readings"),
    [
        ("Result below.\nANSWER: 568", [568.0]),
        ("**ANSWER:** 7128.56 EUR", [7128.56]),
        ("ANSWER: 1,234.50", [1234.5]),
        ("ANSWER: 1.234,50 €", [1234.5]),
        ("ANSWER: 12,5 Stunden", [12.5]),
        ("ANSWER: 1,112", [1.112, 1112.0]),
        ("ANSWER: 1.112.000", [1112000.0]),
        ("ANSWER: 1'112.", [1112.0]),
        ("answer: 3\nANSWER: 4", [4.0]),
        ("ANSWER: none", []),
        ("ANSWER: 1.2.3", []),
        ("The total is 568 hours.", []),
        ("", []),
    ],
)
def test_answer_readings(message: str, readings: list[float]) -> None:
    assert answer_readings(message) == readings


def test_check_answer() -> None:
    assert check_answer("ANSWER: 568", 568) == (True, "answer 568 found")
    assert check_answer("ANSWER: 568.004", 568)[0]
    passed, detail = check_answer("ANSWER: 596", 568)
    assert not passed and "596" in detail
    passed, detail = check_answer("done", 568)
    assert not passed and "ANSWER" in detail


def _module(workspace: Path, body: str) -> Path:
    (workspace / "pkg").mkdir(parents=True)
    (workspace / "pkg" / "__init__.py").write_text("")
    (workspace / "pkg" / "calc.py").write_text(body)
    return workspace


def test_call_in_workspace_reports_values_and_errors(tmp_path: Path) -> None:
    body = """
def half(x):
    print("noise on stdout")
    return {"half": 10 // x, "obj": object() if x == 5 else 0}
"""
    ws = _module(tmp_path, body)
    results = call_in_workspace(ws, "pkg.calc", "half", [[2], [0], [5]])
    assert results[0] == {"ok": {"half": 5, "obj": 0}}
    assert str(results[1]["error"]).startswith("ZeroDivisionError: ")
    obj = results[2]["ok"]
    assert isinstance(obj, dict) and str(obj["obj"]).startswith("<object object")


def test_call_in_workspace_raises_when_the_module_cannot_be_imported(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="ModuleNotFoundError"):
        call_in_workspace(tmp_path, "missing.module", "f", [[]])


def test_expect_results_reports_the_first_mismatch(tmp_path: Path) -> None:
    ws = _module(tmp_path, "def double(x):\n    return x * 2 if x < 3 else -1\n")
    assert expect_results(ws, "pkg.calc", "double", [([1], 2), ([2], 4)]) == (True, "all 2 cases of double match")
    passed, detail = expect_results(ws, "pkg.calc", "double", [([1], 2), ([3], 6)])
    assert not passed and detail == "double(3,): expected 6, got {'ok': -1}"
