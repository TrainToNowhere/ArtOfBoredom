import json
import os
import subprocess
from pathlib import Path

import pytest

from silly_questions.config import Settings
from silly_questions.eval.cli import main
from silly_questions.eval.snapshot import snapshot
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from tests.unit.eval import fake_claude
from tests.unit.eval.fake_claude import payload

REPO = Path(__file__).resolve().parents[3]
ENV = {"HOME": "/home/nobody", "SQ_VECTOR_DIM": "8", "SQ_DATA_DIR": "/nonexistent/data"}
SUBSET = ("confc-payment-timeout", "confc-mailer-retry", "commit-message")


def fakes(settings: Settings) -> tuple[FakeEmbedder, FakeReranker]:
    return FakeEmbedder(dim=settings.vector_dim), FakeReranker()


@pytest.fixture
def tasks_dir(tmp_path: Path) -> Path:
    """A small task directory (a pair and a human task) that points at the repository's workspaces."""
    root = tmp_path / "t" / "eval"
    (root / "tasks").mkdir(parents=True)
    for name in ("workspaces", "checkers", "solutions"):
        (root / name).symlink_to(REPO / "eval" / name)
    for task_id in SUBSET:
        (root / "tasks" / f"{task_id}.yaml").write_text((REPO / "eval/tasks" / f"{task_id}.yaml").read_text())
    return root / "tasks"


def test_commands_refuse_to_start_without_confirm(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {})
    for command in ("calibrate", "probe", "run"):
        assert main([command, "--out", str(tmp_path / "o"), "--claude-bin", claude_bin], env=ENV) == 2
    assert not (bin_dir / "calls.jsonl").exists() and not (tmp_path / "o").exists()
    err = capsys.readouterr().err
    assert "spends subscription quota" in err and "--confirm" in err


def test_calibrate_prints_a_verdict_per_variant(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload()})
    code = main(
        ["calibrate", "--out", str(tmp_path / "o"), "--runs", "1", "--claude-bin", claude_bin, "--confirm"], env=ENV
    )
    assert code == 0
    saved = json.loads((tmp_path / "o" / "calibration.json").read_text())
    assert len(saved["records"]) == 16 and set(saved["verdicts"].values()) == {"not-sufficient"}
    out = capsys.readouterr().out
    assert "confc-mailer-retry: not-sufficient" in out and "invalid pairs to replace" in out
    assert "none" not in out.splitlines()[-1]


def test_calibrate_reports_when_no_pair_is_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tasks_dir: Path
) -> None:
    task_dir = tasks_dir
    solution = REPO / "eval/solutions/confc-mailer-retry"
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": payload(), "solve_from": str(solution)})
    main(
        [
            "calibrate",
            "--out",
            str(tmp_path / "o"),
            "--runs",
            "1",
            "--claude-bin",
            claude_bin,
            "--tasks",
            str(task_dir),
            "--confirm",
        ],
        env=ENV,
    )
    assert "confc-mailer-retry: not-needed" in capsys.readouterr().out  # solved without the fact


def test_probe_runs_six_and_extrapolates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bin_dir = tmp_path / "bin"
    claude_bin = fake_claude.install(bin_dir, {"payload": payload(tokens=95)})  # 100 tokens, 0.01 USD per run
    code = main(
        ["probe", "--out", str(tmp_path / "o"), "--claude-bin", claude_bin, "--model", "sonnet", "--confirm"],
        env=ENV,
        models=fakes,
    )
    assert code == 0
    assert len(fake_claude.calls(bin_dir)) == 6
    out = capsys.readouterr().out
    assert "mean 100 tokens per run" in out and "extrapolated for 288 runs: 28800 tokens" in out
    assert "extrapolated cost: 2.88 USD" in out


def test_probe_without_cost_information_prints_tokens_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": {"result": "x"}})
    main(["probe", "--out", str(tmp_path / "o"), "--claude-bin", claude_bin, "--confirm"], env=ENV, models=fakes)
    assert "USD" not in capsys.readouterr().out


def test_full_run_writes_the_report_and_reuses_a_given_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tasks_dir: Path
) -> None:
    from silly_questions.config import load_settings
    from silly_questions.store.db import open_store

    src = load_settings({**ENV, "SQ_DATA_DIR": str(tmp_path / "src")})
    src.data_dir.mkdir()
    open_store(src.main_db, src.quarantine_db, vector_dim=8).close()
    snap = snapshot(src, tmp_path / "frozen")
    original, variant = REPO / "eval/solutions/confc-payment-timeout", REPO / "eval/solutions/confc-mailer-retry"
    bin_dir = tmp_path / "bin"
    notes = tmp_path.resolve() / "o/D/run-1/data/notes.md"
    claude_bin = fake_claude.install(
        bin_dir,
        {"payload": payload(10)},  # B: the human task comes first (originals sorted by id)
        {"payload": payload(10), "solve_from": str(original), "health": True},  # B original: solved
        {"payload": payload(10), "solve_from": str(variant)},  # B variant: solved
        {"payload": payload(10)},  # C: nothing solved (3 calls)
        {"payload": payload(10)},
        {"payload": payload(10)},
        # A: cheaper than B's mean (15), so failed logic tasks get a second attempt (5 calls, listed one by one
        # because only the last behaviour of the fake repeats and D's follow)
        *[{"payload": payload(1)}] * 5,
        {"payload": payload(10)},  # D: human task
        {"payload": payload(10), "solve_from": str(original), "overwrite": {str(notes): "a note"}},  # D original
        {"payload": payload(10)},  # D variant: not solved
    )
    code = main(
        ["run", "--out", str(tmp_path / "o"), "--runs", "1", "--claude-bin", claude_bin, "--snapshot", str(snap),
         "--tasks", str(tasks_dir), "--confirm"],
        env=ENV,
        models=fakes,
    )  # fmt: skip
    assert code == 0
    calls = fake_claude.calls(bin_dir)
    assert len(calls) == 3 + 3 + 5 + 3  # B, C, A with two retries (original and variant), D
    assert "decision: grey" in capsys.readouterr().out  # B − A = 100 %, but A has no success: no cost ratio
    report = json.loads((tmp_path / "o" / "report.json").read_text())
    assert (
        report["diff"] == 1.0
        and report["variants"]["B"]["solved"] == 1
        and report["success"]["human"]["A"]["runs"] == 1
    )
    assert report["funnel"]["B"]["original_solved"] == 1.0 and set(report["funnel"]) == {"B", "C"}
    assert report["notes_active"] is True and report["diff_b_d"] == 1.0
    assert report["variants"]["D"]["solved"] == 0 and report["originals"]["D"]["solved"] == 1
    assert (tmp_path / "o" / "report.md").is_file()
    assert not (tmp_path / "o" / "snapshot").exists()  # the given snapshot was used


def test_full_run_without_a_snapshot_starts_from_an_empty_store(tmp_path: Path, tasks_dir: Path) -> None:
    claude_bin = fake_claude.install(tmp_path / "bin", {"payload": payload(10)})
    main(
        ["run", "--out", str(tmp_path / "o"), "--runs", "1", "--claude-bin", claude_bin, "--tasks", str(tasks_dir),
         "--confirm"],
        env=ENV,
        models=fakes,
    )  # fmt: skip
    assert (tmp_path / "o/snapshot/memory.db").is_file()
    assert json.loads((tmp_path / "o/report.json").read_text())["decision"] == "no-go"  # nothing was solved


@pytest.mark.parametrize("target, command", [("eval-calibrate", "calibrate"), ("eval-probe", "probe"), ("eval", "run")])
def test_make_targets_refuse_without_confirm_and_never_start_claude(tmp_path: Path, target: str, command: str) -> None:
    out = tmp_path / "out"
    # CLAUDE_BIN points nowhere: even a broken guard could not spend quota
    base = [target, f"EVAL_OUT={out}", "CLAUDE_BIN=/nonexistent/claude"]
    refused = subprocess.run(
        ["make", *base], cwd=REPO, capture_output=True, text=True, env={**os.environ, "CONFIRM": ""}
    )
    assert refused.returncode != 0 and not out.exists()
    assert "spends subscription quota" in refused.stdout and "refusing to run without CONFIRM=1" in refused.stdout
    for value in ("0", "yes"):
        again = subprocess.run(["make", *base, f"CONFIRM={value}"], cwd=REPO, capture_output=True, text=True)
        assert again.returncode != 0 and not out.exists()
    dry = subprocess.run(
        ["make", "-n", *base, "CONFIRM=1", "EVAL_MODEL=sonnet"], cwd=REPO, capture_output=True, text=True
    )
    assert dry.returncode == 0
    expected = f"-m silly_questions.eval {command} --out {out} --runs 3 --claude-bin /nonexistent/claude --confirm"
    assert f"{expected} --model sonnet" in dry.stdout


@pytest.mark.parametrize(
    ("edits", "line"),
    [
        (True, "arm D changed its notes file: yes"),
        (False, "arm D changed its notes file: NO - check --add-dir and the D output (README)"),
    ],
)
def test_probe_says_whether_arm_d_changed_its_notes_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], edits: bool, line: str
) -> None:
    notes = tmp_path.resolve() / "o/probe-4/D/run-1/data/notes.md"
    behaviour = {"payload": payload()}
    edit = {**behaviour, "overwrite": {str(notes): "a note"}} if edits else behaviour
    claude_bin = fake_claude.install(tmp_path / "bin", behaviour, behaviour, behaviour, edit, behaviour)
    main(["probe", "--out", str(tmp_path / "o"), "--claude-bin", claude_bin, "--confirm"], env=ENV, models=fakes)
    assert [row for row in capsys.readouterr().out.splitlines() if row.startswith("arm D")] == [line]
