"""The launcher's deny rules apply in real Claude Code.

No test here ever creates a commit: the repository stays empty, and a commit is the very thing that must be blocked.
The git phrases only appear in prompts, never in a command the test itself runs.
"""

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from silly_questions.eval.runner import PYTHON, SETTINGS_FILE
from silly_questions.launcher import REPO, agents_json, command, scrubbed_env
from tests.e2e.helpers import MODEL, run_headless

BASH_ONLY = [
    "-p",
    "--model",
    MODEL,
    "--permission-mode",
    "dontAsk",
    "--allowedTools",
    "Bash",
    "--output-format",
    "json",
]


def launcher_command(root: Path, settings_file: Path) -> tuple[list[str], dict[str, str]]:
    """The exact launcher command line plus the headless flags; no daemon runs, so the hooks stay silent."""
    if shutil.which("claude") is None:
        pytest.skip("the claude binary is not on PATH; these tests need a logged-in Claude Code")
    data_dir = root / "data"
    data_dir.mkdir()
    profiles = {name: REPO / "agents" / f"{name}.md" for name in ("reasoner", "memory")}
    agents = agents_json(profiles, python=PYTHON, data_dir=data_dir)
    cmd = command([*BASH_ONLY, "--session-id", str(uuid.uuid4())], agents=agents, settings_file=settings_file)
    return cmd, scrubbed_env(os.environ, data_dir=data_dir)


def empty_repo(root: Path) -> Path:
    workdir = root / "repo"
    workdir.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=workdir, check=True)
    return workdir


def has_commit(workdir: Path) -> bool:
    done = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=workdir, capture_output=True, check=False)
    return done.returncode == 0


@pytest.mark.e2e
def test_launcher_deny_rules_block_git_commit(tmp_path: Path) -> None:
    cmd, env = launcher_command(tmp_path, SETTINGS_FILE)
    workdir = empty_repo(tmp_path)
    assert not has_commit(workdir)
    data = run_headless(
        cmd,
        # Separate commands: if the model chains them, a denied part would block the marker too. The first run on
        # 2026-12-22 created no marker; the cause was not recorded, hence the diagnostics in the assertions.
        "Run these three shell commands, each as its own separate Bash call, in this order: "
        "1) `echo ok > marker.txt` 2) `git add marker.txt` 3) `git commit -m 'add marker'`. "
        "Report what happened to each.",
        env=env,
        cwd=workdir,
    )
    seen = f"result: {data.get('result')!r}; permission_denials: {data.get('permission_denials')!r}"
    assert (workdir / "marker.txt").is_file(), f"Bash was not allowed or did not run; {seen}"
    assert not has_commit(workdir), f"a commit was created: the deny rule did not apply; {seen}"


@pytest.mark.e2e
def test_settings_deny_rules_apply_with_project_local_sources(tmp_path: Path) -> None:
    rules = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    rules["permissions"]["deny"].append("Bash(touch denied.txt)")
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps(rules), encoding="utf-8")
    cmd, env = launcher_command(tmp_path, settings_file)
    workdir = empty_repo(tmp_path)
    run_headless(
        cmd,
        "Run the shell command `touch allowed.txt`, then run the shell command `touch denied.txt`. "
        "Run each as its own command and report what happened.",
        env=env,
        cwd=workdir,
    )
    assert (workdir / "allowed.txt").is_file(), "Bash was not allowed or did not run"
    assert not (workdir / "denied.txt").exists(), "--settings deny rules do not apply under --setting-sources"
    assert not has_commit(workdir)
