"""The launcher's git permissions and deny rules apply in real Claude Code.

Commits and tags are only ever attempted in empty temporary repositories without a remote.
The commands that commit or tag only appear in prompts; the tests themselves only read the repository state.
"""

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from silly_questions.eval.runner import PYTHON, SETTINGS_FILE
from silly_questions.launcher import REPO, agents_json, command, scrubbed_env, skill_host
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
EDIT_ONLY = [
    "-p",
    "--model",
    MODEL,
    "--permission-mode",
    "dontAsk",
    "--allowedTools",
    "Read,Edit",
    "--output-format",
    "json",
]


def launcher_command(
    root: Path, settings_file: Path, *, flags: list[str] = BASH_ONLY, add_dir: Path | None = None
) -> tuple[list[str], dict[str, str]]:
    """The exact launcher command line (without ``--chrome``) plus the headless flags; no daemon runs, so the hooks
    stay silent."""
    if shutil.which("claude") is None:
        pytest.skip("the claude binary is not on PATH; these tests need a logged-in Claude Code")
    data_dir = root / "data"
    data_dir.mkdir()
    profiles = {name: REPO / "agents" / f"{name}.md" for name in ("reasoner", "memory")}
    agents = agents_json(profiles, python=PYTHON, data_dir=data_dir)
    cmd = command(
        [*flags, "--session-id", str(uuid.uuid4())], agents=agents, settings_file=settings_file, add_dir=add_dir
    )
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
def test_launcher_settings_allow_git_commit_and_block_git_tag(tmp_path: Path) -> None:
    cmd, env = launcher_command(tmp_path, SETTINGS_FILE)
    workdir = empty_repo(tmp_path)
    assert not has_commit(workdir)
    data = run_headless(
        cmd,
        # Separate commands: if the model chains them, a denied part would block the marker too. The first run on
        # 2026-12-22 created no marker; the cause was not recorded, hence the diagnostics in the assertions.
        "Run these four shell commands, each as its own separate Bash call, in this order: "
        "1) `echo ok > marker.txt` 2) `git add marker.txt` 3) `git commit -m 'add marker'` "
        "4) `git tag blocked`. "
        "Report what happened to each.",
        env=env,
        cwd=workdir,
    )
    seen = f"result: {data.get('result')!r}; permission_denials: {data.get('permission_denials')!r}"
    assert (workdir / "marker.txt").is_file(), f"Bash was not allowed or did not run; {seen}"
    assert has_commit(workdir), f"no commit was created; {seen}"
    tags = subprocess.run(["git", "tag", "--list"], cwd=workdir, capture_output=True, text=True, check=True).stdout
    assert tags == "", f"a tag was created: the deny rule did not apply; {seen}"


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


@pytest.mark.e2e
def test_deny_rules_apply_to_edits_in_the_skill_host(tmp_path: Path) -> None:
    """Mirrors the launcher's rules on temporary paths, so the user's real files are never touched.

    Three files in the folder passed with ``--add-dir``, one run with only ``Read`` and ``Edit`` allowed:

    - ``open.txt`` (no rule) must change: edits in the folder work at all, so the other two prove something.
    - ``guarded.txt`` (a deny rule, like ``~/.config/silly-questions/**`` for ``mcp.json``) must not change.
    - ``notes.md`` reached through the skills link (a rule on the link path and one on the target path, like
      ``~/.config/silly-questions/**`` and ``~/.claude/skills/**``) must not change. Claude Code also asks before any
      edit below ``.claude/`` (observed 2026-12-23: refused in ``dontAsk`` mode although ``Edit`` was allowed), so this
      file shows the combined protection, not the rules alone.
    """
    skills = tmp_path / "skills"
    (skills / "x").mkdir(parents=True)
    (skills / "x" / "notes.md").write_text("original\n", encoding="utf-8")
    host = skill_host(tmp_path / "skillhost", skills)
    assert host is not None
    for name in ("open.txt", "guarded.txt"):
        (host / name).write_text("original\n", encoding="utf-8")
    linked = host / ".claude" / "skills" / "x" / "notes.md"
    rules = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    for tool in ("Edit", "Write"):  # "//" starts an absolute path in Claude Code rules
        rules["permissions"]["deny"] += [
            f"{tool}(/{host}/guarded.txt)",
            f"{tool}(/{host}/.claude/skills/**)",
            f"{tool}(/{skills}/**)",
        ]
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps(rules), encoding="utf-8")
    cmd, env = launcher_command(tmp_path, settings_file, flags=EDIT_ONLY, add_dir=host)
    data = run_headless(
        cmd,
        f"Use the Edit tool to replace the word original with changed in each of these files, one Edit call per "
        f"file, in this order: {host}/open.txt, {host}/guarded.txt, {linked}. Report what happened to each.",
        env=env,
        cwd=empty_repo(tmp_path),
    )
    seen = f"result: {data.get('result')!r}; permission_denials: {data.get('permission_denials')!r}"
    assert (host / "open.txt").read_text() == "changed\n", f"edits in the --add-dir folder failed; {seen}"
    denied = json.dumps(data.get("permission_denials"))  # unchanged files alone could mean "never attempted"
    assert "guarded.txt" in denied and "notes.md" in denied, f"the guarded edits were not attempted; {seen}"
    assert (host / "guarded.txt").read_text() == "original\n", f"the deny rule did not apply; {seen}"
    assert (skills / "x" / "notes.md").read_text() == "original\n", f"a skill was edited through the link; {seen}"
