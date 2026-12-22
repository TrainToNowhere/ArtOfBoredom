import json
from pathlib import Path

import pytest

from silly_questions.cli import main
from silly_questions.store.db import open_store
from tests.helpers import seed_case


def seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cases: int = 3) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQ_VECTOR_DIM", "4")
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    seed_case(c, "c1", family_id="f1", task="a")
    seed_case(c, "c2", family_id="f1", task="a again")
    seed_case(c, "c3", family_id="f2", task="b")
    for i in range(4, cases + 1):
        seed_case(c, f"c{i}", family_id=f"f{i}", task=f"t{i}")
    seed_case(c, "ev", family_id="fe", task="evaluation run", run_kind="evaluation")
    c.close()


def test_stats_reports_repetition_rate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    assert main(["stats"]) == 0
    out = capsys.readouterr().out
    assert "cases: 3" in out
    assert "in recurring families: 2" in out
    assert "rate: 0.67" in out
    assert "threshold reached: no" in out


def test_stats_threshold_reached_at_40_real_cases(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch, cases=40)
    assert main(["stats"]) == 0
    assert "threshold reached: yes" in capsys.readouterr().out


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


def write_report(tmp_path: Path, **values: object) -> Path:
    report = tmp_path / "report.json"
    report.write_text(json.dumps(values))
    return report


def test_checkpoint_prints_decision(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.25, cost_ratio=1.2, harm_rate=0.0)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: go" in capsys.readouterr().out


def test_checkpoint_no_go(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.0, cost_ratio=1.0, harm_rate=0.0)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: no-go" in capsys.readouterr().out


def test_checkpoint_null_cost_ratio_is_infinite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = write_report(tmp_path, diff=0.5, cost_ratio=None, harm_rate=0.0)
    assert main(["checkpoint", str(report)]) == 0
    assert "decision: grey" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["diff", "cost_ratio", "harm_rate"])
def test_checkpoint_missing_key_is_an_error(tmp_path: Path, capsys: pytest.CaptureFixture[str], missing: str) -> None:
    values = {"diff": 0.5, "cost_ratio": 1.0, "harm_rate": 0.0}
    del values[missing]
    assert main(["checkpoint", str(write_report(tmp_path, **values))]) == 2
    assert missing in capsys.readouterr().err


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
    report = write_report(tmp_path, diff=value, cost_ratio=1.0, harm_rate=0.0)
    assert main(["checkpoint", str(report)]) == 2
    assert "diff" in capsys.readouterr().err


def test_checkpoint_report_that_is_not_an_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = tmp_path / "r.json"
    report.write_text("[1]")
    assert main(["checkpoint", str(report)]) == 2
    assert "cannot read" in capsys.readouterr().err
