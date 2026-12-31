import subprocess
from collections.abc import Sequence
from typing import Any

import pytest

from gambler.timer import Timer, TimerError


class FakeSystemd:
    def __init__(self, active: bool = False, code: int = 0) -> None:
        self.active, self.code = active, code
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        out = ""
        if "is-active" in argv:
            return subprocess.CompletedProcess(argv, 0 if self.active else 3, "", "")
        if "show" in argv:
            out = "Fri 2027-01-01 12:30:00 CET\n"
        return subprocess.CompletedProcess(argv, self.code, out, "no bus" if self.code else "")


def test_the_timer_starts_a_run_at_minute_0_and_30() -> None:
    systemd = FakeSystemd()
    Timer(systemd).start(["/python", "-m", "gambler.cli"], {"PATH": "/bin"})
    [argv] = systemd.calls
    assert argv[:3] == ["systemd-run", "--user", "--unit=gambler"]
    assert "--on-calendar=*:0/30" in argv
    assert "--property=RuntimeMaxSec=25min" in argv
    assert "--setenv=PATH=/bin" in argv
    assert argv[-4:] == ["--", "/python", "-m", "gambler.cli"]


def test_stopping_ends_the_timer_but_not_a_running_run() -> None:
    systemd = FakeSystemd()
    Timer(systemd).stop()
    assert systemd.calls == [["systemctl", "--user", "stop", "gambler.timer"]]


def test_state_and_next_run() -> None:
    assert Timer(FakeSystemd(active=True)).active()
    assert not Timer(FakeSystemd()).active()
    systemd = FakeSystemd(active=True)
    assert Timer(systemd).run_active()
    assert systemd.calls[0][-1] == "gambler.service"
    assert Timer(FakeSystemd()).next_run() == "Fri 2027-01-01 12:30:00 CET"


def test_a_failure_of_systemd_is_not_hidden() -> None:
    with pytest.raises(TimerError, match="no bus"):
        Timer(FakeSystemd(code=1)).start(["x"], {})
