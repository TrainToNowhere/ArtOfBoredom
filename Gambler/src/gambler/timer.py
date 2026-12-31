"""The timer that starts a run every 30 minutes: a transient systemd user unit, nothing is installed.

It ends at logout or shutdown. While a run is still active, systemd does not start another one.
"""

import subprocess
from collections.abc import Callable, Mapping, Sequence

UNIT = "gambler"
EVERY_30_MINUTES = "*:0/30"
MAX_RUN = "25min"  # the run ends its agent after 20; this is for a run that hangs itself
Runner = Callable[..., subprocess.CompletedProcess[str]]


class TimerError(Exception):
    """systemd refused."""


class Timer:
    def __init__(self, runner: Runner = subprocess.run) -> None:
        self._runner = runner

    def active(self) -> bool:
        return self._is_active("timer")

    def run_active(self) -> bool:
        """A run started by the timer; it can outlive the timer."""
        return self._is_active("service")

    def next_run(self) -> str:
        return self._checked(
            "systemctl", "--user", "show", f"{UNIT}.timer", "--property=NextElapseUSecRealtime", "--value"
        ).strip()

    def start(self, command: Sequence[str], env: Mapping[str, str]) -> None:
        self._checked(
            "systemd-run",
            "--user",
            f"--unit={UNIT}",
            "--description=Gambler: a trading run every 30 minutes",
            "--collect",  # forget a failed run, so that the name is free again
            f"--on-calendar={EVERY_30_MINUTES}",
            "--timer-property=AccuracySec=1s",
            f"--property=RuntimeMaxSec={MAX_RUN}",
            *(f"--setenv={key}={value}" for key, value in env.items()),
            "--",
            *command,
        )

    def stop(self) -> None:
        """No new runs; one that is active finishes."""
        self._checked("systemctl", "--user", "stop", f"{UNIT}.timer")

    def _is_active(self, kind: str) -> bool:
        return self._call("systemctl", "--user", "is-active", "--quiet", f"{UNIT}.{kind}").returncode == 0

    def _checked(self, *argv: str) -> str:
        done = self._call(*argv)
        if done.returncode != 0:
            raise TimerError(done.stderr.strip() or f"{argv[0]} failed with exit code {done.returncode}")
        return done.stdout

    def _call(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return self._runner(argv, capture_output=True, text=True, check=False, timeout=30)
