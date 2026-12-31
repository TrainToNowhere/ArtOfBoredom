import json
from datetime import timedelta
from pathlib import Path

import pytest

from silly_questions.cli import AUTOMATIC, COUNTING_FROM, main
from silly_questions.events.recorder import format_timestamp
from silly_questions.store.db import open_store
from tests.helpers import make_version_1_store, seed_case, seed_entry, seed_step, seed_use

BOUNDS = {"diff_low": 0.1, "diff_b_d_low": 0.1}


def seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cases: int = 3) -> None:
    """``cases`` counted cases with one entry each, a second entry and a use for ``c1``, and cases that do not count."""
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SQ_VECTOR_DIM", "4")
    start = format_timestamp(COUNTING_FROM)
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    for i in range(1, cases + 1):
        seed_case(c, f"c{i}", family_id=f"f{i}", task=f"t{i}", recorded_at=start)
        seed_entry(c, f"a{i}", case_id=f"c{i}", question_id=f"question{i}")
    seed_entry(c, "extra", case_id="c1", question_id="qx")
    seed_use(c, "a1", session_id="s2")
    seed_case(c, "lookup", family_id="fl", task="nothing new found", recorded_at=start)
    before = format_timestamp(COUNTING_FROM - timedelta(seconds=1))
    seed_case(c, "old", family_id="fo", task="before the start", recorded_at=before)
    seed_entry(c, "a_old", case_id="old", question_id="q_old")
    seed_case(c, "ev", family_id="fe", task="evaluation run", run_kind="evaluation", recorded_at=start)
    seed_entry(c, "a_ev", case_id="ev", question_id="q_ev", run_kind="evaluation")
    c.close()


def test_stats_reports_subtasks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    assert main(["stats"]) == 0
    assert capsys.readouterr().out == (
        f"counting from: {format_timestamp(COUNTING_FROM)}\ncases with a new entry: 3\nsubtasks: 4\n"
        "needed again: 1 (from another session: 1)\nrate: 0.25\nquestion answered before: 0\nthreshold reached: no\n"
    )


def test_stats_can_show_a_category_and_the_rest_after_the_total(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch)
    assert main(["stats"]) == 0
    total = capsys.readouterr().out
    assert main(["stats", "--category", "trading"]) == 0
    out = capsys.readouterr().out
    numbers = total.partition("\n")[2].partition("threshold")[0]
    nothing = "cases with a new entry: 0\nsubtasks: 0\nneeded again: 0 (from another session: 0)\nrate: 0.00\n"
    nothing += "question answered before: 0\n"
    assert out == f"{total}\ncategory 'trading':\n{nothing}\nall other cases:\n{numbers}"


def test_stats_decides_without_the_cases_of_an_automatic_system(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(tmp_path, monkeypatch, cases=2)
    assert main(["stats"]) == 0
    before = capsys.readouterr().out
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    c.execute("insert into category values ('cat', ?, '2026-12-31')", (AUTOMATIC,))
    for i in range(40):
        seed_case(c, f"g{i}", family_id=f"g{i}", task="run", recorded_at=format_timestamp(COUNTING_FROM))
        seed_entry(c, f"g_a{i}", case_id=f"g{i}", question_id=f"g_q{i}")
        c.execute("insert into item_category(item_id, category_id) values (?, 'cat')", (f"g{i}",))
    c.execute(
        "insert into protocol(id, at, actor, session_id, operation, target_id, occasion, justification, run_kind) "
        "values ('p_g', 't', 'memory', 'g_session', 'create', 'g0', 'case:g0', 'test data', 'real')"
    )
    for (used,) in c.execute("select id from answer where id not like 'g_%'").fetchall():
        seed_use(c, used, session_id="g_session")  # a case of the system needed the entries of the user
    c.close()
    assert main(["stats"]) == 0
    decisive, _, automatic = capsys.readouterr().out.partition("\n\n")
    assert f"{decisive}\n" == before.replace("\n\n", "\n")
    assert automatic.startswith("automatic cases, category 'gambler' (not decisive):\ncases with a new entry: 40\n")


@pytest.mark.parametrize(("cases", "reached"), [(39, "no"), (40, "yes")])
def test_stats_threshold_counts_cases_with_a_new_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, cases: int, reached: str
) -> None:
    seed(tmp_path, monkeypatch, cases=cases)
    assert main(["stats"]) == 0
    assert f"cases with a new entry: {cases}\n" in (out := capsys.readouterr().out)
    assert f"threshold reached: {reached}\n" in out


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
    assert "cases with a new entry: 3" in capsys.readouterr().out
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


def seed_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A case with a full path (``c1``) and a newer real one from before origins were recorded (``c2``)."""
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    c = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4)
    seed_case(c, "c1", family_id="f1", task="fix\x1b[2J it", recorded_at="2026-12-30T00:00:00Z")
    seed_entry(c, "a1", case_id="c1", question_id="q1")
    seed_entry(c, "a2", case_id="c1", question_id="q1", supersedes="a1", context_json='{"app": "X"}')
    step = "insert into case_question(case_id, question_id, position, asked, user_input) values ('c1','q1',?,?,?)"
    for position, user_input in enumerate(("Mach X", None, "Und?")):
        c.execute(step, (position, f"What is {position + 1}?", user_input))
    origin = "insert into case_origin(case_id, position, parent_position, parent_question_id) values ('c1',?,?,?)"
    for parent in ((1, 0, None), (2, 0, None), (2, 1, None), (2, None, "q1")):
        c.execute(origin, parent)
    solution = "insert into case_solution(case_id, position, item_id, new) values ('c1',?,?,?)"
    for row in ((0, "a1", 0), (0, "a2", 1), (1, "ans_q", 1)):
        c.execute(solution, row)
    insert = (
        "insert into hypothesis(id, case_id, question_id, statement, outcome, suspected_cause, recorded_at, position) "
    )
    c.execute(insert + "values ('h1','c1','q1','it is Y','refuted','Y is off','2026-12-30',0)")
    seed_case(c, "c2", family_id="f1", task="next", recorded_at="2026-12-31T00:00:00Z", follows="c1")
    seed_step(c, "c2", "q1", 0)
    seed_entry(c, "a3", case_id="c2", question_id="q3")
    c.execute(insert + "values ('h2','c2',null,'it is Z','open',null,'2026-12-31',null)")
    seed_case(c, "ev", family_id="fe", task="eval", run_kind="evaluation", recorded_at="2027-01-01T00:00:00Z")
    c.close()


def test_path_shows_how_the_user_input_led_to_questions_and_solutions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_path(tmp_path, monkeypatch)
    before = {f.name: f.read_bytes() for f in tmp_path.iterdir()}
    assert main(["path", "c1"]) == 0
    assert capsys.readouterr().out == (
        "case: c1  2026-12-30T00:00:00Z  outcome: open\n"
        "task: 'fix\\x1b[2J it'\n"
        "\n1. 'What is 1?'\n"
        "   question: 'Question q1?'\n"
        "   raised by: user input 'Mach X'\n"
        "   tried: 'it is Y' (refuted: 'Y is off')\n"
        "   solved by: a1 (known, invalidated) 'found'\n"
        "   solved by: a2 (new) {'app': 'X'} 'found'\n"
        "   led to: 2, 3\n"
        "\n2. 'What is 2?'\n"
        "   question: 'Question q1?'\n"
        "   raised by: the solution of 1\n"
        "   solved by: ans_q (new, in quarantine: make quarantine-ls)\n"
        "   led to: 3\n"
        "\n3. 'What is 3?'\n"
        "   question: 'Question q1?'\n"
        "   raised by: user input 'Und?' and the solution of 1 and the solution of 2 "
        "and the solution of 'Question q1?' in the case before\n"
        "   solved by: nothing recorded\n"
    )
    assert {f.name: f.read_bytes() for f in tmp_path.iterdir()} == before


def test_path_without_a_case_shows_the_latest_real_one_and_names_gaps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_path(tmp_path, monkeypatch)
    assert main(["path"]) == 0
    assert capsys.readouterr().out == (
        "case: c2  2026-12-31T00:00:00Z  outcome: open\n"
        "continues: c1\n"
        "task: 'next'\n"
        "\n1. 'Question q1?'\n"
        "   raised by: not recorded\n"
        "   solved by: nothing recorded\n"
        "\nnot linked to a step:\n"
        "   tried: 'it is Z' (open)\n"
        "   found: a3 (new) 'found'\n"
    )


@pytest.mark.parametrize("args", [["path", "ghost"], ["path"]])
def test_path_of_an_unknown_case_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.setenv("SQ_DATA_DIR", str(tmp_path))
    open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=4).close()
    assert main(args) == 2
    assert "no such case" in capsys.readouterr().err
