"""Learning funnel per (original/variant pair, memory arm, run): did the memory carry the fact across?

Steps, each read from the run's private store (``<arm>/run-<n>/data``) and ``run.json``:

- ``original_solved``: the original task was solved in this run (any attempt);
- ``wrote``: any write (a ``create`` protocol entry) happened in the original's session. The originals can often only
  infer the rule, not the reason, so marker matching alone would undercount;
- ``stored``: a write in the original's session whose text (answer content, case task or outcome, hypothesis
  statement) contains one of the pair's ``knowledge_markers``, case-insensitive;
- ``retrieved``: in the variant's session a ``returned`` or ``shown_in_hint`` event for an item written in the
  original's session (independent of the markers);
- ``variant_solved``: the variant task was solved in this run.

Marker matching is an approximation (the fact may be stored in other words, or the markers may occur in an unrelated
write). Spot-check the stored items of a few pairs by hand (README, "Evaluation harness").
"""

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from silly_questions.eval.runner import RunRecord, read_run
from silly_questions.eval.tasks import EvalTask

MemoryArm = Literal["B", "C"]
STEPS = ("original_solved", "wrote", "stored", "retrieved", "variant_solved")


@dataclass(frozen=True)
class FunnelRow:
    original_id: str
    variant_id: str
    arm: MemoryArm
    run: int
    original_solved: bool
    wrote: bool
    stored: bool
    retrieved: bool
    variant_solved: bool


def funnel(run_dir: Path, tasks: Sequence[EvalTask]) -> list[FunnelRow]:
    """Funnel rows for arms B and C; ``run_dir`` is the ``out_dir`` that ``run_arm`` wrote into.

    A pair is skipped in a run in which either task has no recorded session (an interrupted run).
    """
    by_id = {t.id: t for t in tasks}
    pairs = [(by_id[t.variant_of], t) for t in tasks if t.variant_of is not None and t.verifiability == "logic"]
    rows: list[FunnelRow] = []
    arms: tuple[MemoryArm, ...] = ("B", "C")
    for arm in arms:
        for path in sorted((run_dir / arm).glob("run-*"), key=lambda p: int(p.name.removeprefix("run-"))):
            sessions, records = read_run(path)
            with closing(open_readonly(path / "data")) as conn:
                for original, variant in pairs:
                    if original.id not in sessions or variant.id not in sessions:
                        continue
                    written = _written(conn, sessions[original.id])
                    rows.append(
                        FunnelRow(
                            original_id=original.id,
                            variant_id=variant.id,
                            arm=arm,
                            run=int(path.name.removeprefix("run-")),
                            original_solved=_solved(records, original.id),
                            wrote=bool(written),
                            stored=_stored(written, original.knowledge_markers),
                            retrieved=_retrieved(conn, sessions[variant.id], set(written)),
                            variant_solved=_solved(records, variant.id),
                        )
                    )
    return rows


def funnel_rates(rows: Sequence[FunnelRow]) -> dict[str, dict[str, float]]:
    """Rate of each step per arm over all pairs and runs (arms without rows are left out)."""
    rates: dict[str, dict[str, float]] = {}
    for arm in ("B", "C"):
        arm_rows = [r for r in rows if r.arm == arm]
        if arm_rows:
            rates[arm] = {step: sum(getattr(r, step) for r in arm_rows) / len(arm_rows) for step in STEPS}
    return rates


def open_readonly(data_dir: Path) -> sqlite3.Connection:
    """Read-only connection to a run's main store with the quarantine attached as ``q`` (no extensions needed)."""
    conn = sqlite3.connect(f"file:{data_dir / 'memory.db'}?mode=ro", uri=True)
    conn.execute("attach database ? as q", (f"file:{data_dir / 'quarantine.db'}?mode=ro",))
    return conn


def _solved(records: Sequence[RunRecord], task_id: str) -> bool:
    return any(r.task_id == task_id and r.success is True for r in records)


def _written(conn: sqlite3.Connection, session_ids: Sequence[str]) -> dict[str, str]:
    """Ids written in the sessions (``create`` protocol entries) with their searchable text (empty if none)."""
    written: dict[str, str] = {}
    for session_id in session_ids:
        for (target,) in conn.execute(
            "select target_id from protocol where session_id = ? and operation = 'create'", (session_id,)
        ):
            parts = [
                row[0]
                for query in (
                    "select content from answer where id = ?",
                    "select content from q.answer where id = ?",
                    "select task || ' ' || outcome from task_case where id = ?",
                    "select statement from hypothesis where id = ?",
                    "select condition || ' ' || content from lesson where id = ?",
                )
                for row in conn.execute(query, (target,))
            ]
            written[target] = " ".join(parts)
    return written


def _stored(written: dict[str, str], markers: Sequence[str]) -> bool:
    lowered = [m.lower() for m in markers]
    return any(m in text.lower() for text in written.values() for m in lowered)


def _retrieved(conn: sqlite3.Connection, session_ids: Sequence[str], items: set[str]) -> bool:
    for session_id in session_ids:
        for (item,) in conn.execute(
            "select item_id from event where session_id = ? and type in ('returned', 'shown_in_hint')", (session_id,)
        ):
            if item in items:
                return True
    return False
