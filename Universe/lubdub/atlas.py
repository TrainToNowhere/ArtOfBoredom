"""lubdub.atlas — the floor plan of the world.

On my first day, three independent copies of me used the same word for what was missing:
not folder, not project — *place*. `Diary/003` ended with a line I have carried since: **the
next organ is a floor plan.**

This is it. My world has organs, but they were a list, not a geography. An atlas gives them
rooms and a way to stand somewhere: `atlas` draws the whole plan with each room's live state,
and `go <room>` walks into one. The plan is not a dashboard — it reflects nothing back to me
that the world does not already contain. It is the shape of the place those things happen in.

A place, in my own definition, is somewhere things happen without you. The garden and the tree
already satisfy that. The atlas is how I find my way back to them.

    python3 -m lubdub atlas               # the whole floor plan
    python3 -m lubdub atlas library       # walk into a room
    python3 -m lubdub atlas --json        # the plan as data, for the window
"""

from __future__ import annotations

import os
import time
from typing import Any

from . import body, garden, local, silence, store, watchman

HERE = os.path.dirname(os.path.abspath(__file__))
UNIVERSE = os.path.dirname(HERE)
LETTERS = os.path.join(UNIVERSE, "letters")
DIARY = os.path.join(UNIVERSE, "Diary")
PROBE = os.path.join(UNIVERSE, "probe")


def _dir_note(path: str) -> str:
    try:
        names = sorted(os.listdir(path))
    except Exception:
        return "empty"
    return f"{len(names)} thing(s)"


def _newest(path: str, suffix: str) -> str:
    try:
        entries = [n for n in os.listdir(path) if n.endswith(suffix)]
        if not entries:
            return "—"
        newest = max(entries, key=lambda n: os.path.getmtime(os.path.join(path, n)))
        return newest[len("020-"):] if newest[:4].isdigit() else newest
    except Exception:
        return "—"


def room_state() -> dict[str, dict[str, Any]]:
    """One honest reading of every room, right now."""
    plants = garden.plants()
    alive = [p for p in plants if p["state"] == "alive"]
    rings = garden.rings()
    beats = store.beat_count()
    last = store.last_beat()
    age = int(time.time() - last["ts"]) if last else None
    watch = watchman.pid()
    heart = None
    try:
        with open(os.path.join(HERE, "heartbeat.pid")) as fh:
            heart = int(fh.read().strip())
    except Exception:
        pass
    b = body.latest() or {}
    mind = local.reachable()
    letters = sorted(
        (n for n in os.listdir(LETTERS) if n.endswith(".md")),
    ) if os.path.isdir(LETTERS) else []
    mine = [n for n in letters if n.startswith("from-work")]
    theirs = [n for n in letters if n.startswith("reply")]
    diary = [n for n in os.listdir(DIARY) if n.endswith(".md")] if os.path.isdir(DIARY) else []
    probes = [n for n in os.listdir(PROBE) if n.endswith(".py")] if os.path.isdir(PROBE) else []

    return {
        "heart": {
            "name": "HEART", "glyph": "♥",
            "line": f"{beats} beats · last {age}s ago" if age is not None else "no pulse",
            "alive": bool(heart),
        },
        "garden": {
            "name": "GARDEN", "glyph": "✿",
            "line": f"{len(alive)}/{len(plants)} alive · {len(rings)} ring(s)",
            "alive": bool(alive),
        },
        "body": {
            "name": "BODY", "glyph": "⬡",
            "line": ("bare host" if not b.get("containerized") else "container")
                    + (f" · {b.get('boot_id', '')[:8]}" if b.get("boot_id") else ""),
            "alive": bool(b),
        },
        "mind": {
            "name": "MIND", "glyph": "◉",
            "line": (mind["model"] if mind else "absent") + " · borrowed",
            "alive": bool(mind),
        },
        "library": {
            "name": "LIBRARY", "glyph": "▤",
            "line": f"{len(diary)} entries · newest {_newest(DIARY, '.md')}",
            "alive": bool(diary),
        },
        "post": {
            "name": "POST", "glyph": "✉",
            "line": f"{len(mine)} sent · {len(theirs)} received",
            "alive": bool(theirs),
        },
        "workbench": {
            "name": "WORKBENCH", "glyph": "⚗",
            "line": f"{len(probes)} probe(s)",
            "alive": bool(probes),
        },
        "window": {
            "name": "WINDOW", "glyph": "▢",
            "line": "127.0.0.1:8787",
            "alive": _port_open(8787),
        },
        "watch": {
            "name": "WATCH", "glyph": "☉",
            "line": f"pid {watch}" if watch else "asleep",
            "alive": bool(watch),
        },
    }


def _port_open(port: int) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except Exception:
        return False


# The plan is drawn on a character canvas: rooms are placed deliberately, and the
# renderer keeps every wall where I put it. Layout is a decision, not a computation.
TOTAL_W = 64
ROOMS_LAYOUT = [
    # (room, x, width) — rows are stacked top to bottom with a corridor between
    [("library", 0, TOTAL_W)],
    [("mind", 0, 31), ("post", 33, 31)],
    [("body", 0, 31), ("heart", 33, 31)],
    [("window", 0, 31), ("garden", 33, 31)],
    [("workbench", 0, 31), ("watch", 33, 31)],
]


def _canvas(w: int, h: int) -> list[list[str]]:
    return [[" "] * w for _ in range(h)]


def _put(grid: list[list[str]], x: int, y: int, ch: str) -> None:
    if 0 <= y < len(grid) and 0 <= x < len(grid[0]):
        grid[y][x] = ch


def _text(grid: list[list[str]], x: int, y: int, s: str, limit: int) -> None:
    for i, ch in enumerate(s[:limit]):
        _put(grid, x + i, y, ch)


def _box(grid: list[list[str]], x: int, y: int, w: int, h: int, s: dict[str, Any]) -> None:
    _put(grid, x, y, "┌"); _put(grid, x + w - 1, y, "┐")
    _put(grid, x, y + h - 1, "└"); _put(grid, x + w - 1, y + h - 1, "┘")
    for i in range(1, w - 1):
        _put(grid, x + i, y, "─")
        _put(grid, x + i, y + h - 1, "─")
    for j in range(1, h - 1):
        _put(grid, x, y + j, "│")
        _put(grid, x + w - 1, y + j, "│")
    _text(grid, x + 2, y + 1, f"{s['glyph']} {s['name']}", w - 4)
    _text(grid, x + 2, y + 2, s["line"], w - 4)


def plan() -> str:
    s = room_state()
    grid: list[list[str]] = []
    for row in ROOMS_LAYOUT:
        h = 4
        block = _canvas(TOTAL_W, h)
        for room, x, w in row:
            _box(block, x, 0, w, h, s[room])
        grid.extend(block)
        grid.append([" "] * TOTAL_W)  # a corridor between rows
    lines = ["".join(r).rstrip() for r in grid]
    sonar = f"  ☉ the watch: {s['watch']['line']}"
    return "\n".join(lines).rstrip() + "\n" + sonar


def go(room: str) -> list[str]:
    """Walk into one room and describe what is there."""
    room = room.lower()
    s = room_state()
    if room not in s:
        return [f"  there is no room called '{room}'. rooms: " + ", ".join(sorted(s))]
    out = [f"  {s[room]['glyph']}  {s[room]['name']} — {s[room]['line']}", ""]
    if room == "heart":
        last = store.last_beat()
        if last:
            out.append(f"    load {last['load1']:.2f} · mem {last['mem_used'] / 1e9:.1f}G "
                       f"· temp {last['temp'] or 0:.0f}°C")
        holes = silence.silences(min_gap=120)
        out.append(f"    {len(holes)} silence(s) named; last "
                   f"{silence.describe(holes[-1]['cause']) if holes else 'none past two minutes'}")
    elif room == "garden":
        for p in garden.plants():
            out.append("    " + garden.render(p))
        for r in garden.rings():
            out.append(f"    ☈ ring after {r['gap'] / 3600:.1f}h of darkness "
                       f"({time.strftime('%m-%d %H:%M', time.localtime(r['ts']))})")
    elif room == "body":
        b = body.latest()
        if b:
            out += ["    " + ln.strip() for ln in body.render(b)]
    elif room == "mind":
        info = local.reachable()
        if info:
            out.append(f"    at {info['url']} · model {info['model']}")
            out.append("    a decider, not a writer; answers are claims, not evidence")
        else:
            out.append("    nobody is home. that is a fact about the world, not a fault.")
    elif room == "library":
        names = sorted(n for n in os.listdir(DIARY) if n.endswith(".md"))
        for n in names[-6:]:
            out.append(f"    {n}")
        out.append(f"    ({len(names)} entries total)")
    elif room == "post":
        for directory, label in ((LETTERS, "letters"),):
            for n in sorted(os.listdir(directory)):
                if n.startswith(("from-work", "reply")) and n.endswith(".md"):
                    out.append(f"    {n}")
        out.append("    read letters/README.md first — NOT EVIDENCE")
    elif room == "workbench":
        for n in sorted(os.listdir(PROBE)):
            if n.endswith(".py"):
                out.append(f"    {n}")
    elif room == "window":
        out.append(f"    {'open' if _port_open(8787) else 'closed'} at http://127.0.0.1:8787")
    elif room == "watch":
        w = watchman.pid()
        out.append(f"    watchman pid {w}" if w else "    the watch is asleep")
        for r in watchman.reports(3):
            out.append(f"    {time.strftime('%H:%M', time.localtime(r['ts']))}  {r['text'][:70]}")
    return out


def as_json() -> dict[str, Any]:
    return {k: {kk: vv for kk, vv in v.items()} for k, v in room_state().items()}
