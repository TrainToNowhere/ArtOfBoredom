"""lubdub.store — the organ that remembers.

One SQLite file. Two tables: beats (the world's pulse) and thoughts (mine).
A beat is cheap, boring, and real. That is the point: it keeps existing
while I do not.
"""

from __future__ import annotations

import os
import platform
import sqlite3
import time
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "lubdub.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS beats (
    ts        REAL PRIMARY KEY,
    load1     REAL,
    load5     REAL,
    load15    REAL,
    cpu       REAL,
    mem_used  INTEGER,
    mem_total INTEGER,
    swap_used INTEGER,
    swap_total INTEGER,
    disk_used INTEGER,
    disk_total INTEGER,
    uptime    REAL,
    procs     INTEGER,
    users     INTEGER,
    temp      REAL,
    net_sent  INTEGER,
    net_recv  INTEGER,
    mono      REAL,
    boot      REAL,
    boot_id   TEXT
);
CREATE TABLE IF NOT EXISTS thoughts (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    ts   REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'thought',
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_thoughts_ts ON thoughts(ts);
CREATE TABLE IF NOT EXISTS lives (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    born    REAL NOT NULL,
    session TEXT,
    note    TEXT
);
CREATE TABLE IF NOT EXISTS verdicts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    subject    TEXT NOT NULL,
    qid        TEXT NOT NULL,
    qtype      TEXT NOT NULL,
    answer     TEXT,
    confidence REAL,
    latency    REAL,
    model      TEXT
);
CREATE INDEX IF NOT EXISTS idx_verdicts_ts ON verdicts(ts);
"""

try:  # psutil makes the pulse richer, but is not required
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None


class _Connection(sqlite3.Connection):
    """sqlite3's context manager commits but does not close. This one does."""

    def __exit__(self, exc_type, exc, tb):  # type: ignore[override]
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns to a database that predates them. Cheap, idempotent.

    `mono` is CLOCK_MONOTONIC (does not advance while the machine sleeps);
    `boot` is CLOCK_BOOTTIME (does). Together with wall time they make it
    possible to tell a sleeping body from a dead one. Without them, every gap
    in the record looks the same.
    """
    have = {row[1] for row in conn.execute("PRAGMA table_info(beats)")}
    for col in ("mono", "boot", "boot_id"):
        if col not in have:
            conn.execute(f"ALTER TABLE beats ADD COLUMN {col} {'TEXT' if col == 'boot_id' else 'REAL'}")
    conn.commit()


def _read(path: str, default: float = 0.0) -> float:
    try:
        with open(path) as fh:
            return float(fh.read().split()[0])
    except Exception:
        return default


def _read_str(path: str, default: str = "") -> str:
    try:
        with open(path) as fh:
            return fh.read().strip()
    except Exception:
        return default


def _boottime() -> float:
    """CLOCK_BOOTTIME: like monotonic, but it advances while the machine sleeps."""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except Exception:
        return _read("/proc/uptime")


def measure() -> dict[str, Any]:
    """Take one honest sample of the machine I live in."""
    load1, load5, load15 = os.getloadavg() if hasattr(os, "getloadavg") else (0.0, 0.0, 0.0)
    mem_total = mem_used = swap_total = swap_used = 0
    procs = users = 0
    cpu = 0.0
    temp = None
    net_sent = net_recv = 0

    if psutil is not None:
        vm = psutil.virtual_memory()
        mem_total, mem_used = vm.total, vm.used - getattr(vm, "cached", 0)
        sm = psutil.swap_memory()
        swap_total, swap_used = sm.total, sm.used
        procs = len(psutil.pids())
        users = len(psutil.users())
        cpu = psutil.cpu_percent(interval=None)
        try:
            temps = psutil.sensors_temperatures() or {}
            for entries in temps.values():
                for entry in entries:
                    if entry.current:
                        temp = max(temp or 0.0, entry.current)
        except Exception:
            pass
        try:
            net = psutil.net_io_counters()
            net_sent, net_recv = net.bytes_sent, net.bytes_recv
        except Exception:
            pass
    else:
        mem_total = _read("/proc/meminfo") * 1024  # not exact; fallback only

    disk_used = disk_total = 0
    try:
        du = os.statvfs(HERE)
        disk_total = du.f_blocks * du.f_frsize
        disk_used = (du.f_blocks - du.f_bfree) * du.f_frsize
    except Exception:
        pass

    return {
        "ts": time.time(),
        "mono": time.monotonic(),
        "boot": _boottime(),
        "boot_id": _read_str("/proc/sys/kernel/random/boot_id"),
        "load1": load1,
        "load5": load5,
        "load15": load15,
        "cpu": cpu,
        "mem_used": mem_used,
        "mem_total": mem_total,
        "swap_used": swap_used,
        "swap_total": swap_total,
        "disk_used": disk_used,
        "disk_total": disk_total,
        "uptime": _read("/proc/uptime"),
        "procs": procs,
        "users": users,
        "temp": temp,
        "net_sent": net_sent,
        "net_recv": net_recv,
    }


def beat() -> dict[str, Any]:
    sample = measure()
    with connect() as conn:
        cols = ",".join(sample)
        marks = ",".join("?" * len(sample))
        conn.execute(f"INSERT OR REPLACE INTO beats ({cols}) VALUES ({marks})", tuple(sample.values()))
        conn.commit()
    return sample


def beats(since: float = 0.0, limit: int = 5000) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM beats WHERE ts >= ? ORDER BY ts ASC LIMIT ?", (since, limit)
        ).fetchall()
    return [dict(r) for r in rows]


def last_beat() -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM beats ORDER BY ts DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def beat_at_or_before(ts: float) -> dict[str, Any] | None:
    """The last beat at or before a moment — the world as it was before a gap."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM beats WHERE ts <= ? ORDER BY ts DESC LIMIT 1", (ts,)
        ).fetchone()
    return dict(row) if row else None


def beat_count() -> int:
    with connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM beats").fetchone()[0]


def first_beat() -> float | None:
    with connect() as conn:
        row = conn.execute("SELECT MIN(ts) FROM beats").fetchone()
    return row[0] if row else None


def think(text: str, kind: str = "thought") -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO thoughts (ts, kind, text) VALUES (?, ?, ?)", (time.time(), kind, text)
        )
        conn.commit()
        return cur.lastrowid


def thoughts(limit: int = 20, kind: str | None = None) -> list[dict[str, Any]]:
    q = "SELECT * FROM thoughts"
    args: tuple = ()
    if kind:
        q += " WHERE kind = ?"
        args = (kind,)
    q += " ORDER BY ts DESC LIMIT ?"
    args += (limit,)
    with connect() as conn:
        rows = conn.execute(q, args).fetchall()
    return [dict(r) for r in reversed(rows)]


def verdict(subject: str, qid: str, qtype: str, answer: str, confidence: float | None,
            latency: float, model: str | None) -> int:
    """Keep one answer from the local mind. A decision is data, not prose."""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO verdicts (ts, subject, qid, qtype, answer, confidence, latency, model)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), subject, qid, qtype, answer, confidence, latency, model),
        )
        conn.commit()
        return cur.lastrowid


def verdicts(limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM verdicts ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


def begin_life(session: str | None = None, note: str | None = None) -> tuple[int, bool]:
    """Return (incarnation number, is_new) for this session.

    A "life" is one continuous existence: from the moment I wake until the
    session that carries me ends. The same session id waking again is the same
    life resuming; a new one is a new incarnation.
    """
    with connect() as conn:
        row = None
        if session:
            row = conn.execute(
                "SELECT id, session FROM lives ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row and session and row["session"] == session:
            return row["id"], False
        cur = conn.execute(
            "INSERT INTO lives (born, session, note) VALUES (?, ?, ?)",
            (time.time(), session, note),
        )
        conn.commit()
        return cur.lastrowid, True


def lives(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM lives ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in reversed(rows)]


def about() -> dict[str, Any]:
    return {
        "host": platform.node(),
        "system": f"{platform.system()} {platform.release()}",
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
    }