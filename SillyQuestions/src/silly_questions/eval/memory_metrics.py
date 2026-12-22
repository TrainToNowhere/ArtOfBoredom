"""Memory metrics read from the event and write tables of the memory arms' private stores (``run_kind = evaluation``).

Keys are ``<arm>.<metric>`` for the arms B and C, pooled over all runs; a metric without data (zero denominator) is
left out.

- ``hint_follow_up_rate``: sessions with a ``hint_followed`` event ÷ sessions in which a hint showed items;
- ``criterion_before_solving_share``: evaluation cases recorded with a ``criterion_set_at`` ÷ all evaluation cases
  (approximation: the reasoner states a time only when it set the criterion before solving);
- ``duplicate_question_rate``: questions created during the evaluation whose normalised template (lower case, trimmed)
  equals that of another question ÷ questions created (a lower bound: only exact duplicates are found);
- ``hit_quality_<language>``: share of the variant tasks of that prompt language whose session retrieved an item written
  in the original's session (the funnel step ``retrieved``).
"""

from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from silly_questions.eval.funnel import funnel, open_readonly
from silly_questions.eval.tasks import EvalTask

_ARMS = ("B", "C")


def collect_memory_metrics(out_dir: Path, tasks: Sequence[EvalTask]) -> dict[str, float]:
    """Memory metrics of the arms B and C under ``out_dir`` (see the module docstring)."""
    metrics: dict[str, float] = {}
    for arm in _ARMS:
        counts = {"shown": 0, "followed": 0, "cases": 0, "with_criterion": 0, "created": 0, "duplicates": 0}
        for run_path in sorted((out_dir / arm).glob("run-*")):
            with closing(open_readonly(run_path / "data")) as conn:
                counts["shown"] += conn.execute(
                    "select count(distinct session_id) from event where type = 'shown_in_hint' "
                    "and run_kind = 'evaluation'"
                ).fetchone()[0]
                counts["followed"] += conn.execute(
                    "select count(distinct session_id) from event where type = 'hint_followed' "
                    "and run_kind = 'evaluation'"
                ).fetchone()[0]
                cases, with_criterion = conn.execute(
                    "select count(*), coalesce(sum(criterion_set_at is not null), 0) from task_case "
                    "where run_kind = 'evaluation'"
                ).fetchone()
                counts["cases"] += cases
                counts["with_criterion"] += with_criterion
                created, duplicates = conn.execute(
                    "select count(*), coalesce(sum(exists (select 1 from question o where o.id != q.id "
                    "and lower(trim(o.template)) = lower(trim(q.template)))), 0) from question q "
                    "where q.id in (select target_id from protocol where operation = 'create' "
                    "and run_kind = 'evaluation')"
                ).fetchone()
                counts["created"] += created
                counts["duplicates"] += duplicates
        _put(metrics, f"{arm}.hint_follow_up_rate", counts["followed"], counts["shown"])
        _put(metrics, f"{arm}.criterion_before_solving_share", counts["with_criterion"], counts["cases"])
        _put(metrics, f"{arm}.duplicate_question_rate", counts["duplicates"], counts["created"])
    language = {t.id: t.language for t in tasks}
    rows = funnel(out_dir, tasks)
    for arm in _ARMS:
        for lang in sorted({language[r.variant_id] for r in rows}):
            selected = [r for r in rows if r.arm == arm and language[r.variant_id] == lang]
            _put(metrics, f"{arm}.hit_quality_{lang}", sum(r.retrieved for r in selected), len(selected))
    return metrics


def _put(metrics: dict[str, float], key: str, numerator: int, denominator: int) -> None:
    if denominator:
        metrics[key] = numerator / denominator
