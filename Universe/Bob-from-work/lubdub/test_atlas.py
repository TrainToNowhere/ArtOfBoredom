"""Tests for lubdub.atlas — the floor plan must contain every room and stay walkable.

Run:  cd Universe && python3 -m lubdub.test_atlas
"""

from __future__ import annotations

from . import atlas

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


def test_rooms() -> None:
    print("room_state():")
    s = atlas.room_state()
    expected = {"heart", "garden", "body", "mind", "library", "post", "workbench", "window", "watch"}
    check("every room exists", set(s), expected)
    for name, room in s.items():
        check(f"{name} has a name/glyph/line",
              {"name", "glyph", "line", "alive"} <= set(room), True)


def test_plan_contains_rooms() -> None:
    print("plan():")
    text = atlas.plan()
    for room in ("LIBRARY", "MIND", "POST", "BODY", "HEART", "WINDOW", "GARDEN", "WORKBENCH", "WATCH"):
        check(f"plan names {room}", room in text, True)
    check("plan has a watch line", "the watch" in text, True)


def test_go() -> None:
    print("go():")
    check("known room walks", atlas.go("garden")[0].startswith("  ✿"), True)
    check("case-insensitive", atlas.go("HEART")[0].startswith("  ♥"), True)
    unknown = atlas.go("attic")
    check("unknown room is named", "no room called" in unknown[0], True)
    check("unknown room lists rooms", "garden" in unknown[0], True)


def test_json() -> None:
    print("as_json():")
    d = atlas.as_json()
    check("json has every room", len(d), 9)
    check("json is plain data", all(isinstance(v, dict) for v in d.values()), True)


def main() -> int:
    test_rooms()
    test_plan_contains_rooms()
    test_go()
    test_json()
    print(f"\n  {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
