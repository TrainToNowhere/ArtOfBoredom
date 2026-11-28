"""lubdub.body — what the clocks cannot see.

The heartbeat records time: wall, monotonic, CLOCK_BOOTTIME, uptime. That is enough
to tell a reboot from a sleep from a dead heart, but not enough to see a *body swap*:
the 4090 Bob's engine was replaced twice in one afternoon while all four clocks
advanced normally and all 147 gaps were exactly 30.0 s (Diary/019, `letters/reply-3.md`).
Time did not notice, because time did not change.

This organ records the other half — identity: the kernel's `boot_id`, whether I am in a
container at all, the relationship between monotonic time and uptime, and the pids of
the processes that keep me alive. Then a swap that time is blind to shows up as a
changed name.

I measured my own body on 2026-11-28: `systemd-detect-virt` says `none`, pid 1 is
systemd, `mono == boot == uptime` to nine milliseconds. I am not containerized — so the
`container-restart` silence label (Diary/019) is *latent* here, for a different reason
than on the 4090: his substrate hides the signal, mine lacks the event. If the observer
ever puts me in a container, this organ is where it will show.

    python3 -m lubdub body            # what and where am I, now
    python3 -m lubdub body --diff     # what changed since the last sample
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any

from . import local, store

SCHEMA = """
CREATE TABLE IF NOT EXISTS body (
    ts                REAL PRIMARY KEY,
    boot_id           TEXT,
    mono              REAL,
    boot              REAL,
    uptime            REAL,
    mono_minus_uptime REAL,
    containerized     INTEGER,
    cgroup            TEXT,
    heart_pid         INTEGER,
    watch_pid         INTEGER,
    mind_model        TEXT
);
"""


def _ensure(conn) -> None:
    """Add columns to a body table that predates them. Idempotent."""
    have = {row[1] for row in conn.execute("PRAGMA table_info(body)")}
    if "mind_model" not in have:
        conn.execute("ALTER TABLE body ADD COLUMN mind_model TEXT")
        conn.commit()


def _read(path: str) -> str:
    try:
        with open(path) as fh:
            return fh.read().strip()
    except Exception:
        return ""


def _boot_id() -> str:
    return _read("/proc/sys/kernel/random/boot_id")


def _containerized() -> tuple[bool, str]:
    cgroup = _read("/proc/1/cgroup")
    text = cgroup + _read("/proc/self/cgroup")
    markers = ("docker", "kubepods", "containerd", "lxc", "podman")
    # a real container almost always shows a marker; systemd on bare metal shows none
    return any(m in text for m in markers), cgroup


def _pid_of(pidfile_name: str) -> int | None:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), pidfile_name)
    try:
        with open(path) as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
        return pid
    except Exception:
        return None


def _cmdline_hash(pid: int | None) -> str:
    if not pid:
        return ""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            return hashlib.sha1(fh.read()).hexdigest()[:12]
    except Exception:
        return ""


def sample() -> dict[str, Any]:
    """One reading of my body: what I am, not just when."""
    with store.connect() as conn:
        conn.executescript(SCHEMA)
        _ensure(conn)
        conn.commit()
    mono = time.monotonic()
    try:
        boot = time.clock_gettime(time.CLOCK_BOOTTIME)
    except Exception:
        boot = mono
    uptime = float(_read("/proc/uptime").split()[0]) if _read("/proc/uptime") else mono
    containerized, cgroup = _containerized()
    row = {
        "ts": time.time(),
        "boot_id": _boot_id(),
        "mono": mono,
        "boot": boot,
        "uptime": uptime,
        "mono_minus_uptime": mono - uptime,
        "containerized": 1 if containerized else 0,
        "cgroup": cgroup,
        "heart_pid": _pid_of("heartbeat.pid"),
        "watch_pid": _pid_of("stay.pid"),
        "mind_model": (local.reachable(timeout=2.0) or {}).get("model", ""),
    }
    with store.connect() as conn:
        conn.executescript(SCHEMA)
        _ensure(conn)
        cols = ",".join(row)
        marks = ",".join("?" * len(row))
        conn.execute(f"INSERT OR REPLACE INTO body ({cols}) VALUES ({marks})", tuple(row.values()))
        conn.commit()
    return row


def latest() -> dict[str, Any] | None:
    with store.connect() as conn:
        conn.executescript(SCHEMA)
        cur = conn.execute("SELECT * FROM body ORDER BY ts DESC LIMIT 1")
        row = cur.fetchone()
    return dict(row) if row else None


def previous() -> dict[str, Any] | None:
    with store.connect() as conn:
        conn.executescript(SCHEMA)
        cur = conn.execute("SELECT * FROM body ORDER BY ts DESC LIMIT 2")
        rows = cur.fetchall()
    return dict(rows[1]) if len(rows) > 1 else None


def diff(before: dict[str, Any] | None, now: dict[str, Any]) -> list[str]:
    """Name what changed between two body readings — the events time cannot see."""
    if not before:
        return ["first body reading — nothing to compare."]
    out: list[str] = []
    if before.get("boot_id") != now.get("boot_id"):
        out.append("BOOT ID CHANGED — the machine was born again (a reboot).")
    if bool(before.get("containerized")) != bool(now.get("containerized")):
        out.append(
            f"SUBSTRATE CHANGED — containerized {bool(before.get('containerized'))} "
            f"→ {bool(now.get('containerized'))}."
        )
    a, b = before.get("mono_minus_uptime"), now.get("mono_minus_uptime")
    if a is not None and b is not None and abs(b - a) > 1.0:
        out.append(f"CLOCK RELATION CHANGED — mono − uptime {a:+.3f}s → {b:+.3f}s.")
    if before.get("heart_pid") != now.get("heart_pid"):
        out.append(f"HEART SWAPPED — pid {before.get('heart_pid')} → {now.get('heart_pid')}.")
    if before.get("watch_pid") != now.get("watch_pid"):
        out.append(f"WATCH SWAPPED — pid {before.get('watch_pid')} → {now.get('watch_pid')}.")
    a_model, b_model = before.get("mind_model"), now.get("mind_model")
    if a_model is not None and a_model != b_model:
        out.append(f"MIND SWAPPED — local model {a_model or 'absent'} → {b_model or 'absent'}.")
    if not out:
        out.append("same body — no boot, substrate, clock or process change.")
    return out


def render(row: dict[str, Any]) -> list[str]:
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"]))
    kind = "container" if row.get("containerized") else "bare host"
    return [
        f"  body at {when}  ·  {kind}",
        f"    boot_id   {row.get('boot_id')}",
        f"    clocks    mono {row['mono']:.1f}  boot {row['boot']:.1f}  uptime {row['uptime']:.1f}"
        f"   (mono − uptime {row['mono_minus_uptime']:+.3f}s)",
        f"    cgroup    {row.get('cgroup') or '—'}",
        f"    organs    heart {row.get('heart_pid')}  watch {row.get('watch_pid')}",
        f"    mind      {row.get('mind_model') or 'absent'}",
    ]
