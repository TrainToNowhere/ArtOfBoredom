import json
from pathlib import Path

import pytest

from silly_questions.cli import main
from silly_questions.store.db import open_store
from tests.helpers import make_version_1_store, seed_case

BOUNDS = {"diff_low": 0.1, "diff_b_d_low": 0.1}


def seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cases: int = 3, follow_ups: int = 0) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQ_VECTOR_DIM", "4")
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    seed_case(c, "c1", family_id="f1", task="a")
    seed_case(c, "c2", family_id="f1", task="a again")
    seed_case(c, "c3", family_id="f2", task="b")
    for i in range(4, cases + 1):
        seed_case(c, f"c{i}", family_id=f"f{i}", task=f"t{i}")
    for i in range(1, follow_ups + 1):
        seed_case(c, f"fu{i}", family_id=f"ff{i}", task=f"next step of b {i}", follows="c3")
    seed_case(c, "ev", family_id="fe", task="evaluation run", run_kind="evaluation")
    c.close()


def test_stats_reports_repetition_rate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "cases: 3\ntasks: 3\ntasks in recurring families: 2\nrate: 0.67\nthreshold reached: no\n" in out


def test_stats_counts_a_follow_up_with_the_task_it_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch, follow_ups=2)
    assert main(["stats"]) == 0
    assert "cases: 5\ntasks: 3\ntasks in recurring families: 2\nrate: 0.67\n" in capsys.readouterr().out


def test_stats_threshold_reached_at_40_real_tasks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch, cases=40)
    assert main(["stats"]) == 0
    assert "threshold reached: yes" in capsys.readouterr().out


def test_stats_threshold_counts_tasks_not_follow_up_cases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch, cases=39, follow_ups=1)
    assert main(["stats"]) == 0
    assert "cases: 40\ntasks: 39\n" in (out := capsys.readouterr().out) and "threshold reached: no" in out


def test_stats_on_a_store_not_yet_migrated_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQ_VECTOR_DIM", "4")
    make_version_1_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    assert main(["stats"]) == 2
    assert "schema version 1" in capsys.readouterr().err


def test_stats_without_a_store_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path / "missing"))
    assert main(["stats"]) == 2
    assert "no memory store" in capsys.readouterr().err
    assert not (tmp_path / "missing").exists()


def test_stats_never_writes_to_the_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The daemon owns the store (spec 4.1); the CLI reads it while the daemon may run.
    seed(tmp_path, monkeypatch)
    (tmp_path / "quarantine.db").unlink()  # a read-write open would create (and migrate) files

    def snapshot() -> dict[str, tuple[int, int, bytes]]:
        return {f.name: (f.stat().st_mtime_ns, f.stat().st_size, f.read_bytes()) for f in tmp_path.iterdir()}

    before = snapshot()
    assert main(["stats"]) == 0
    assert "cases: 3" in capsys.readouterr().out
    assert snapshot() == before


def seed_quarantine(tmp_path: Path, content: str) -> None:
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    c.execute("insert into source values ('s1', 'web_page', 'https://example.org', 'low', '2026-12-01')")
    c.execute("insert into question(id, template, created_at) values ('q1', 'Which port?', '2026-12-01')")
    insert = "insert into q.answer(id, question_id, content, verification, source_id, recorded_at) values (?,?,?,?,?,?)"
    c.execute(insert, ("a2", "q1", content, "none", "s1", "2026-12-02"))
    c.execute(insert, ("a1", "gone", "older", "none", None, "2026-12-01"))
    c.close()


def test_quarantine_ls_shows_answers_with_question_and_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    seed_quarantine(tmp_path, "Port für 80")
    before = {f.name: f.read_bytes() for f in tmp_path.iterdir()}
    assert main(["quarantine", "ls"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("answers in quarantine: 2\n") and out.index("a1  ") < out.index("a2  ")
    assert "a2  2026-12-02  status: active  verification: none\n  question: 'Which port?'\n" in out
    assert "  source: 'web_page', trust low, 'https://example.org'\n  content: 'Port für 80'\n" in out
    assert {f.name: f.read_bytes() for f in tmp_path.iterdir()} == before


def test_quarantine_ls_escapes_untrusted_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    seed_quarantine(tmp_path, "x\n\x1b[2J\x9b\u202e")
    assert main(["quarantine", "ls"]) == 0
    assert r"content: 'x\n\x1b[2J\x9b\u202e'" in capsys.readouterr().out


def test_quarantine_ls_with_an_empty_or_missing_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    assert main(["quarantine", "ls"]) == 0
    assert capsys.readouterr().out == "answers in quarantine: 0\n"
    (tmp_path / "quarantine.db").unlink()
    assert main(["quarantine", "ls"]) == 2
    assert "no quarantine store" in capsys.readouterr().err
    assert not (tmp_path / "quarantine.db").exists()


def write_report(tmp_path: Path, **values: object) -> Path:
    report = tmp_path / "report.json"
    report.write_text(json.dumps(values))
    return report


def test_checkpoint_prints_decision(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.25, cost_ratio=1.2, harm_rate=0.0, diff_b_d=0.2, **BOUNDS, notes_active=True)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: go" in capsys.readouterr().out


def test_checkpoint_no_go(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.0, cost_ratio=1.0, harm_rate=0.0, diff_b_d=0.2, **BOUNDS, notes_active=True)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: no-go" in capsys.readouterr().out


def test_checkpoint_null_cost_ratio_is_infinite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.5, cost_ratio=None, harm_rate=0.0, diff_b_d=0.2, **BOUNDS, notes_active=True)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: grey" in capsys.readouterr().out


@pytest.mark.parametrize(
    "missing", ["diff", "diff_low", "cost_ratio", "harm_rate", "diff_b_d", "diff_b_d_low", "notes_active"]
)
def test_checkpoint_missing_key_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str], missing: str) -> None:
    values = {"diff": 0.5, "cost_ratio": 1.0, "harm_rate": 0.0, "diff_b_d": 0.2, **BOUNDS, "notes_active": True}
    del values[missing]
    assert main(["checkpoint", str(write_report(tmp_path, **values))]) == 2
    assert repr(missing) in capsys.readouterr().err


def test_checkpoint_no_go_when_the_notes_file_is_as_good(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.3, cost_ratio=1.0, harm_rate=0.0, diff_b_d=0.0, **BOUNDS, notes_active=True)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: no-go" in capsys.readouterr().out


@pytest.mark.parametrize("value", [1, "yes", None])
def test_checkpoint_non_boolean_notes_active_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: object
) -> None:
    report = write_report(tmp_path, diff=0.3, cost_ratio=1.0, harm_rate=0.0, diff_b_d=0.2, **BOUNDS, notes_active=value)
    assert main(["checkpoint", str(report)]) == 2
    assert "notes_active" in capsys.readouterr().err


def test_checkpoint_unreadable_report_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["checkpoint", str(tmp_path / "nope.json")]) == 2
    assert "cannot read" in capsys.readouterr().err
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    assert main(["checkpoint", str(bad)]) == 2
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["high", True, None])
def test_checkpoint_non_numeric_value_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], value: object
) -> None:
    report = write_report(
        tmp_path, diff=value, cost_ratio=1.0, harm_rate=0.0, diff_b_d=0.2, **BOUNDS, notes_active=True
    )
    assert main(["checkpoint", str(report)]) == 2
    assert "diff" in capsys.readouterr().err


def test_checkpoint_report_that_is_not_an_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = tmp_path / "r.json"
    report.write_text("[1]")
    assert main(["checkpoint", str(report)]) == 2
    assert "cannot read" in capsys.readouterr().err
