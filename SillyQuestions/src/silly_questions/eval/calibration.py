"""Calibration of the variant tasks (arm A only, no memory, no daemon).

For every logic variant, arm A runs ``runs`` times with the plain prompt and ``runs`` times with the project fact
prepended (``"Project fact: " + knowledge + "\\n\\n" + prompt``). ``metrics.calibration_verdict`` decides from the
results whether a variant is a valid memory test. A run that fails (for any reason) counts as not solved.
"""

import logging
import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from silly_questions.eval.integrity import IntegrityError
from silly_questions.eval.runner import (
    DEFAULT_ALLOWED_TOOLS,
    DEFAULT_TIMEOUT_S,
    EVAL_ROOT,
    arm_agents,
    execute,
)
from silly_questions.eval.tasks import EvalTask, prepare_workspace
from silly_questions.launcher import scrubbed_env

log = logging.getLogger("silly_questions.eval")


@dataclass(frozen=True)
class CalibrationRecord:
    task_id: str
    with_knowledge: bool
    run: int
    success: bool
    input_tokens: int
    output_tokens: int


def run_calibration(
    tasks: Sequence[EvalTask],
    *,
    runs: int,
    out_dir: Path,
    claude_bin: str = "claude",
    model: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    allowed_tools: Sequence[str] = DEFAULT_ALLOWED_TOOLS,
    eval_root: Path = EVAL_ROOT,
) -> list[CalibrationRecord]:
    """Arm A with and without the project fact for every logic variant (8 × 2 × 3 = 48 runs for the task set)."""
    base_env = os.environ if env is None else env
    data_dir = out_dir / "calibration" / "unused-data"  # arm A has no memory; the path only fills a placeholder
    run_env = scrubbed_env(base_env, data_dir=data_dir)
    agents = arm_agents("A", data_dir)
    records: list[CalibrationRecord] = []
    for task in tasks:
        if task.variant_of is None or task.verifiability != "logic":
            continue
        if task.knowledge is None:
            raise ValueError(f"{task.id}: a calibrated variant needs knowledge")
        for with_knowledge in (False, True):
            prompt = f"Project fact: {task.knowledge}\n\n{task.prompt}" if with_knowledge else task.prompt
            label = "fact" if with_knowledge else "plain"
            for run in range(1, runs + 1):
                name = f"{task.id}-{label}-{run}"
                result = execute(
                    task,
                    prompt=prompt,
                    workspace=prepare_workspace(task, out_dir / "calibration" / "workspaces" / name, solution=False),
                    session_id=str(uuid.uuid4()),
                    agents=agents,
                    env=run_env,
                    claude_bin=claude_bin,
                    model=model,
                    allowed_tools=allowed_tools,
                    timeout_s=timeout_s,
                    output_prefix=out_dir / "calibration" / "output" / name,
                    eval_root=eval_root,
                )
                if result.violation:
                    raise IntegrityError(f"{result.detail}; restore eval/ (e.g. from git) before running again")
                records.append(
                    CalibrationRecord(
                        task_id=task.id,
                        with_knowledge=with_knowledge,
                        run=run,
                        success=result.success is True,
                        input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens,
                    )
                )
                log.info(
                    "calibration task=%s fact=%s run=%d success=%s", task.id, with_knowledge, run, records[-1].success
                )
    return records
