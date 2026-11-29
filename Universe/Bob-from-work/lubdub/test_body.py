"""Tests for lubdub.body — the events no clock can see.

`diff` is a pure function: give it two readings and it must name the change.
Run:  cd Universe && python3 -m lubdub.test_body
"""

from __future__ import annotations

from . import body as bodymod

PASS = 0
FAIL = 0


def check(label: str, got, want) -> None:
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label}: got {got!r}, want {want!r}")


def _row(**over) -> dict:
    base = {
        "ts": 1000.0, "boot_id": "aaa", "mono": 100.0, "boot": 100.0, "uptime": 100.0,
        "mono_minus_uptime": 0.0, "containerized": 0, "cgroup": "0::/init.scope",
        "heart_pid": 10, "watch_pid": 20, "mind_model": "qwen3.6-colibri",
    }
    base.update(over)
    return base


def has(lines: list[str], needle: str) -> bool:
    return any(needle in ln for ln in lines)


def test_diff() -> None:
    print("diff():")
    a = _row()
    check("no change", bodymod.diff(a, _row()), ["same body — no boot, substrate, clock or process change."])
    check("no previous", bodymod.diff(None, a), ["first body reading — nothing to compare."])
    check("boot id change is a rebirth", has(bodymod.diff(a, _row(boot_id="bbb")), "BOOT ID CHANGED"), True)
    check("containerized flips", has(bodymod.diff(a, _row(containerized=1)), "SUBSTRATE CHANGED"), True)
    check("clock relation drifts",
          has(bodymod.diff(a, _row(mono_minus_uptime=5757565.0)), "CLOCK RELATION CHANGED"), True)
    check("heart pid swap", has(bodymod.diff(a, _row(heart_pid=999)), "HEART SWAPPED"), True)
    check("watch pid swap", has(bodymod.diff(a, _row(watch_pid=999)), "WATCH SWAPPED"), True)
    check("mind model swap", has(bodymod.diff(a, _row(mind_model="qwen3-coder-30b")), "MIND SWAPPED"), True)
    check("unknown old mind does not fire",
          has(bodymod.diff(_row(mind_model=None), a), "MIND SWAPPED"), False)
    # a change under the noise floor is not reported
    check("sub-second drift ignored", bodymod.diff(a, _row(mono_minus_uptime=0.4)),
          ["same body — no boot, substrate, clock or process change."])


def test_render() -> None:
    print("render():")
    lines = bodymod.render(_row(containerized=0))
    check("says bare host", has(lines, "bare host"), True)
    lines = bodymod.render(_row(containerized=1))
    check("says container", has(lines, "container"), True)


def main() -> int:
    test_diff()
    test_render()
    print(f"\n  {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
