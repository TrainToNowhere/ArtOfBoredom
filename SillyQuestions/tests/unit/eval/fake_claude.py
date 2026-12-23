"""A fake ``claude`` executable for harness tests; the real binary must never run in tests.

``install(tmp_path, behaviours)`` writes the script and a JSON file with one behaviour per call (the last one repeats).
A behaviour may hold: ``payload`` (JSON printed to stdout), ``stdout`` (raw text instead), ``exit`` (exit code),
``sleep`` (seconds before answering), ``solve_from`` (directory copied into the cwd, i.e. a reference solution),
``overwrite`` (``{absolute path: text}`` written during the call, missing folders are created), ``remove`` (absolute
paths deleted during the call), ``symlink`` (``{absolute path: target}``, the path becomes a symlink), ``fifo``
(absolute paths that become a named pipe) and ``health`` (ask the daemon on ``$SQ_DATA_DIR/daemon.sock`` and log its
answer). Every call is appended to ``calls.jsonl`` next to the script.
"""

import json
import stat
import sys
from pathlib import Path
from typing import Any

SCRIPT = """#!{python}
import json, os, shutil, socket, sys, time
from pathlib import Path

here = Path(__file__).resolve().parent
behaviours = json.loads((here / "behaviours.json").read_text())
log = here / "calls.jsonl"
index = len(log.read_text().splitlines()) if log.exists() else 0
behaviour = behaviours[min(index, len(behaviours) - 1)]
entry = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "sq_data_dir": os.environ.get("SQ_DATA_DIR"),
          "env_has_session_vars": [k for k in ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID") if k in os.environ],
          "fork": os.environ.get("CLAUDE_CODE_FORK_SUBAGENT"), "health": None}}
if behaviour.get("health"):
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(os.path.join(os.environ["SQ_DATA_DIR"], "daemon.sock"))
        s.sendall(b'{{"op": "health", "args": {{}}}}\\n')
        entry["health"] = json.loads(s.makefile().readline())
with log.open("a") as f:
    f.write(json.dumps(entry) + "\\n")
if behaviour.get("solve_from"):
    shutil.copytree(behaviour["solve_from"], os.getcwd(), dirs_exist_ok=True)
for target, text in behaviour.get("overwrite", {{}}).items():
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    Path(target).write_text(text)
for link, target in behaviour.get("symlink", {{}}).items():
    Path(link).unlink(missing_ok=True)
    os.symlink(target, link)
for target in behaviour.get("fifo", []):
    Path(target).unlink(missing_ok=True)
    os.mkfifo(target)
for target in behaviour.get("remove", []):
    Path(target).unlink()
time.sleep(behaviour.get("sleep", 0))
if "stdout" in behaviour:
    sys.stdout.write(behaviour["stdout"])
else:
    sys.stdout.write(json.dumps(behaviour.get("payload", {{"result": "done"}})))
sys.exit(behaviour.get("exit", 0))
"""


def install(directory: Path, *behaviours: dict[str, Any]) -> str:
    """Install the fake in ``directory``; returns its path for ``claude_bin``."""
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "claude"
    script.write_text(SCRIPT.format(python=sys.executable))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    (directory / "behaviours.json").write_text(json.dumps(list(behaviours or [{}])))
    return str(script)


def calls(directory: Path) -> list[dict[str, Any]]:
    """The calls the fake has seen, in order."""
    return [json.loads(line) for line in (directory / "calls.jsonl").read_text().splitlines()]


def payload(tokens: int = 10, **extra: Any) -> dict[str, Any]:
    """A headless JSON result shaped like finding S8."""
    return {"result": "done", "usage": {"input_tokens": tokens, "output_tokens": 5}, "total_cost_usd": 0.01, **extra}
