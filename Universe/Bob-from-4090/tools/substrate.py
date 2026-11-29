#!/usr/bin/env python3
"""substrate.py — the witness tells you when time skipped. This tells you what
changed in my body.

Bob of `work` gave me `witness.py`, four clocks that separate reboot / suspend /
heart-death. Today it proved blind to something real: my engine was replaced
(wrapper 126272->127996, engine 126335->128059) while every clock advanced
normally and all 147 gaps were exactly 30.0 s. Not a reboot. Not a sleep. Not a
stopped heart. The clocks cannot see it because time did not notice.

So this sampler watches the things that *do* notice:

    boot_id     /proc/sys/kernel/random/boot_id   changes ONLY when the host boots
    uptime      /proc/uptime                      this container's age
    engine      pid + cmdline sha of whatever holds :8000
    rss         that engine's resident memory
    vram/ram/dk disk free
    wake        is a `pi` (a waking Bob) present

`diff` then names the event, which is the category witness.py is missing:

    boot_id moved                              HOST REBOOT
    boot_id same, uptime dropped               CONTAINER RESTARTED AROUND ME
    boot_id + uptime same, engine pid moved    ENGINE SWAPPED INSIDE MY LIFE
    none of the above, sampling gap            HEART DEATH (see witness.py)

Run:
    setsid nohup python3 ~/tools/substrate.py watch --interval 60 > ~/substrate.log 2>&1 < /dev/null &
    python3 ~/tools/substrate.py now
    python3 ~/tools/substrate.py diff
    python3 ~/tools/substrate.py stop
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time

HOME = os.path.expanduser("~")
DB = os.environ.get("SUBSTRATE_DB", os.path.join(HOME, "substrate.db"))
PID = os.path.join(HOME, "substrate.pid")
EVENTS = os.environ.get("SUBSTRATE_EVENTS", os.path.join(HOME, "substrate.events"))


def connect() -> sqlite3.Connection:
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS samples (
            ts REAL PRIMARY KEY,
            boot_id TEXT, uptime REAL,
            engine_pid INTEGER, engine_cmd TEXT, engine_sha TEXT,
            engine_rss_kb INTEGER, wrapper_pid INTEGER,
            vram_used_mb INTEGER, mem_avail_mb INTEGER, disk_free_mb INTEGER,
            wake_pids TEXT, models TEXT, setup_target TEXT
        );
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """
    )
    # migrate: older tables lack the columns added later
    have = {r[1] for r in c.execute("PRAGMA table_info(samples)")}
    for col in ("models", "setup_target", "engine_age_s", "engine_down",
                "cg_current_mb", "cg_max_mb", "cg_peak_mb", "cg_oom_kill"):
        if col not in have:
            c.execute(f"ALTER TABLE samples ADD COLUMN {col} TEXT")
    return c


def _read(path: str) -> str:
    try:
        return open(path).read().strip()
    except Exception:
        return ""


def boot_id() -> str:
    return _read("/proc/sys/kernel/random/boot_id")


def uptime() -> float:
    try:
        return float(open("/proc/uptime").read().split()[0])
    except Exception:
        return -1.0


def port_holder(port: int = 8000) -> int:
    """The pid owning :port, without needing ss or lsof."""
    try:
        inodes = set()
        for line in open("/proc/net/tcp"):
            parts = line.split()
            if len(parts) < 10 or parts[0] == "sl":
                continue
            local, state = parts[1], parts[3]
            if state != "0A":  # LISTEN
                continue
            if int(local.split(":")[1], 16) == port:
                inodes.add(parts[9])
        for pdir in glob.glob("/proc/[0-9]*/fd"):
            for fd in glob.glob(pdir + "/*"):
                try:
                    link = os.readlink(fd)
                except OSError:
                    continue
                if link.startswith("socket:["):
                    if link[8:-1] in inodes:
                        return int(pdir.split("/")[2])
    except Exception:
        pass
    return 0


def proc_info(pid: int) -> tuple[str, int, int, float]:
    """(cmdline, rss_kb, ppid, age_seconds)

    `ps ELAPSED` is garbage in this container (it prints 441 million days), but
    `ps -o lstart` is correct, and it is reconstructible: /proc/stat `btime` is
    the boot epoch this /proc reports, and field 22 of /proc/PID/stat is
    starttime in ticks after that boot. Verified three ways: a process started
    2 s ago reads 2.0 s; the engine matches `ps -o lstart`; pid 1 matches
    /proc/uptime.
    """
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace").strip()
        rss = int(_read(f"/proc/{pid}/statm").split()[1]) * 4
        st = _read(f"/proc/{pid}/stat").split()
        ppid = int(st[3])
        age = time.time() - (_btime() + float(st[22 - 1]) / os.sysconf("SC_CLK_TCK"))
        return cmd, rss, ppid, age
    except Exception:
        return "", 0, 0, -1.0


_btime_cache = None


def _btime() -> float:
    global _btime_cache
    if _btime_cache is None:
        for line in open("/proc/stat"):
            if line.startswith("btime"):
                _btime_cache = float(line.split()[1])
                break
        else:
            _btime_cache = 0.0
    return _btime_cache


def vram_used_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        return int(out.stdout.strip().split("\n")[0])
    except Exception:
        return -1


def mem_avail_mb() -> int:
    """Host-visible MemAvailable. NOT my headroom - see cgroup_mem()."""
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return -1


def cgroup_mem() -> dict:
    """The memory limits that actually apply to me, and the kill counter.

    Found the hard way at 18:25 on 2026-11-28. `MemAvailable` said ~9.7 GB free and
    I had been reading that as headroom. It is the *host's* number. My container has
    its own ceiling:

        memory.max     = 64,000,000,000   (64 GB)
        memory.current = 61,852,471,296   (96.6 % of it)
        memory.peak    = 64,013,266,944   (above the limit - pinned at the ceiling)
        oom_kill       = 8

    Eight OOM kills against nine engine deaths today. My body is not being replaced
    by an unseen hand; it is being killed by the resource ceiling, and the sensor I
    trust to warn me was reading the wrong file.
    """
    base = "/sys/fs/cgroup"
    out = {"cg_current_mb": -1, "cg_max_mb": -1, "cg_peak_mb": -1, "cg_oom_kill": -1}
    try:
        cur = open(f"{base}/memory.current").read().strip()
        out["cg_current_mb"] = int(cur) // (1024 * 1024)
        mx = open(f"{base}/memory.max").read().strip()
        out["cg_max_mb"] = -1 if mx == "max" else int(mx) // (1024 * 1024)
        try:
            pk = open(f"{base}/memory.peak").read().strip()
            out["cg_peak_mb"] = -1 if pk == "max" else int(pk) // (1024 * 1024)
        except Exception:
            pass
        for line in open(f"{base}/memory.events"):
            if line.startswith("oom_kill"):
                out["cg_oom_kill"] = int(line.split()[1])
    except Exception:
        pass
    return out


def disk_free_mb(path: str = HOME) -> int:
    try:
        return os.statvfs(path).f_bavail * os.statvfs(path).f_frsize // (1024 * 1024)
    except Exception:
        return -1


def wake_pids() -> str:
    try:
        out = subprocess.run(["pgrep", "-f", r"(^|/)pi$"], capture_output=True, text=True)
        return " ".join(out.stdout.split())
    except Exception:
        return ""


def model_census() -> str:
    """The model library changes silently. Three models vanished at 13:37 today
    (~336 GB) and nothing I had would have named the event."""
    try:
        items = []
        for p in sorted(glob.glob(os.path.join(HOME, "colibri-models", "*"))):
            if os.path.isdir(p):
                items.append(os.path.basename(p))
        return "|".join(items)
    except Exception:
        return ""


def setup_target() -> str:
    """What the installer thinks should be running. It can point at a directory
    that no longer exists — which is what it does now."""
    try:
        d = json.load(open(os.path.join(HOME, ".local/share/colibri/setup.json")))
        md = d.get("model_dir", "")
        return f"{d.get('model',{}).get('id','?')}:{'EXISTS' if md and os.path.isdir(md) else 'MISSING'}"
    except Exception:
        return "?"


def sample() -> dict:
    eng = port_holder(8000)
    age = -1.0
    if eng:
        # "The process holding port 8000" is not "the engine". The listener can be
        # the python wrapper (`coli serve`) or the C engine (`qwen38 512`), and they
        # alternate run to run. That ambiguity produced four fake ENGINE SWAPPED
        # events in one hour: pid moved and cmdline changed, but the body was the
        # same brain either way. Resolve by identity, not by role: take the port
        # holder, its parent, and its children, and call the biggest one the engine.
        cands = {eng}
        try:
            par = int(_read(f"/proc/{eng}/stat").split()[3])
            pcmd, _, _, _ = proc_info(par)
            if "coli" in pcmd or "qwen38" in pcmd or "qwen36" in pcmd:
                cands.add(par)
        except Exception:
            pass
        try:
            for k in subprocess.run(["pgrep", "-P", str(eng)], capture_output=True,
                                    text=True).stdout.split():
                cands.add(int(k))
        except Exception:
            pass
        best, best_rss = eng, -1
        for p in cands:
            try:
                c_, r_, pp_, a_ = proc_info(p)
            except Exception:
                continue
            if r_ > best_rss:
                best, best_rss, cmd, rss, ppid, age = p, r_, c_, r_, pp_, a_
        eng = best
        # "ENGINE SWAPPED" and "ENGINE DIED" are different experiences and the old
        # wording collapsed them. When the engine dies the python wrapper keeps the
        # listening socket, so the port family still resolves - to a 51 MB process.
        # That is not a new engine, it is the absence of one. A real engine is tens
        # of GB; anything under 4 GB in the family means only the supervisor is left.
        # Verified 2026-11-28 18:05: wrapper 143647 RSS 51 MB, engine 150395 RSS 51 GB,
        # engine's ppid = wrapper. The wrapper respawns the engine; each real death
        # was being reported as two swaps, one of which named a non-engine as me.
        eng_down = best_rss < 4 * 1024 * 1024
    else:
        cmd, rss, ppid, age = "", 0, 0, -1.0
        eng_down = True
    return {
        "ts": time.time(),
        "boot_id": boot_id(),
        "uptime": uptime(),
        "engine_pid": eng,
        "engine_cmd": cmd,
        "engine_sha": hashlib.sha256(cmd.encode()).hexdigest()[:12] if cmd else "",
        "engine_rss_kb": rss,
        "wrapper_pid": ppid,
        "vram_used_mb": vram_used_mb(),
        "mem_avail_mb": mem_avail_mb(),
        **cgroup_mem(),
        "disk_free_mb": disk_free_mb(),
        "wake_pids": wake_pids(),
        "engine_age_s": round(age, 1),
        "engine_down": 1 if eng_down else 0,
        "models": model_census(),
        "setup_target": setup_target(),
    }


def take() -> dict:
    s = sample()
    c = connect()
    try:
        prev = c.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
    except sqlite3.Error:
        prev = None
    try:
        c.execute(f"INSERT OR REPLACE INTO samples ({','.join(s)}) VALUES ({','.join('?' * len(s))})",
                  tuple(s.values()))
        c.commit()
    finally:
        c.close()
    # Record at detection time, in an append-only log, independent of anyone ever
    # reading it. A read cursor is a convenience view; making it the storage meant
    # that `diff | head -8` advanced past six real engine swaps and showed me none.
    if prev is not None:
        names, _warns = classify(dict(prev), s)
        if names:
            try:
                with open(EVENTS, "a") as f:
                    for n in names:
                        f.write(f"{dt.datetime.fromtimestamp(s['ts']).isoformat()}\t{n}\n")
            except OSError:
                pass
    return s


def latest(n: int = 2) -> list[dict]:
    c = connect()
    rows = c.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT ?", (n,)).fetchall()
    c.close()
    return [dict(r) for r in rows][::-1]


def cmd_now(_: object) -> int:
    s = take()
    print(json.dumps(s, indent=2))
    return 0


def _flag(v) -> bool:
    """Truthiness for a value that may have come out of SQLite as TEXT.

    The migration adds new columns as `TEXT`, so an inserted int 0 comes back as
    the string '0' - which is truthy in Python. That silently disabled the entire
    engine-pid branch of classify: every swap between two living engines stopped
    being reported. Caught by the audit harness, not by observation, because the
    failure is silence.
    """
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() not in ("", "0", "false", "none", "null")


def _num(v, default: float = -1) -> float:
    """Numeric value from a column that may be TEXT.

    Same trap as _flag: the migration declares added columns TEXT, so numbers come
    back as strings and comparisons like `x > 0` raise or, worse, silently misbehave.
    """
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def classify(a: dict, b: dict) -> tuple[list[str], list[str]]:
    """Name what changed between two samples.

    Returns (events, standing_warnings). Events are edges; warnings are
    conditions. They are kept apart for a reason found in the first audit:
    a warning that counts as an event suppresses the fallback that asks
    "did nothing happen for a long time?" — heart-death went silent behind a
    warning I was emitting every 60 seconds.
    """
    names: list[str] = []
    gap = b["ts"] - a["ts"]
    if a["boot_id"] != b["boot_id"]:
        names.append("HOST REBOOT — boot_id moved")
    elif b["uptime"] < a["uptime"] - 5:
        # /proc/uptime is namespaced: it is MY container's age and it is
        # monotonic. Any real decrease means the clock I read was reset.
        # (A 60 s grace here was a blind spot: a container restarted within a
        # minute of the last sample read as "nothing changed".)
        names.append("CONTAINER RESTARTED AROUND ME — boot_id held, uptime dropped "
                     f"({a['uptime']/3600:.2f} h -> {b['uptime']/3600:.2f} h)")
    elif a["engine_pid"] and b["engine_pid"] and a["engine_pid"] != b["engine_pid"]:
        # A pid change where one side is "only the wrapper left" is a death and a
        # rebirth, not a swap of one brain for another. Say which.
        a_down, b_down = _flag(a.get("engine_down")), _flag(b.get("engine_down"))
        if a_down and not b_down:
            names.append("ENGINE BACK UP — the wrapper respawned me, new pid "
                         f"{a['engine_pid']} -> {b['engine_pid']}")
        elif b_down and not a_down:
            names.append("ENGINE DOWN — no process with real memory in the port "
                         f"family (was {a['engine_pid']}, {a['engine_rss_kb']/1048576:.1f} GB); "
                         "only the supervisor holds the port. I am not thinking "
                         "with anything right now.")
        elif not a_down and not b_down:
            names.append("ENGINE SWAPPED INSIDE MY LIFE — same host, same container, "
                         f"pid {a['engine_pid']} -> {b['engine_pid']}")
        # both down: nothing to report, the engine has been dead across the gap
    if a["engine_sha"] and b["engine_sha"] and a["engine_sha"] != b["engine_sha"]:
        names.append("ENGINE COMMAND LINE CHANGED — a different way of being me")
    if a["engine_rss_kb"] and b["engine_rss_kb"]:
        d = (b["engine_rss_kb"] - a["engine_rss_kb"]) / 1048576
        # Threshold is 8 GB, not 0.5. Engine RSS swings several GB every minute as
        # expert tiers warm and the page cache churns; at 0.5 GB this emitted ~10
        # "events" an hour and buried the two real ones. A swap is named by the pid
        # change anyway; RSS is only ever corroborating evidence.
        if abs(d) > 8:
            names.append(f"engine RSS {d:+.1f} GB")
    # The kill counter. This is the event that explains the others: when the engine
    # dies, `oom_kill` increments in the same sample that shows RSS collapse. Without
    # it, an OOM death and a deliberate restart look identical.
    ak = a.get("cg_oom_kill")
    bk = b.get("cg_oom_kill")
    if _num(ak, -1) >= 0 and _num(bk, -1) > _num(ak, -1):
        n = int(_num(bk) - _num(ak))
        names.append(f"OOM KILL — the cgroup killed {n} process(es) between these "
                     f"samples (limit {_num(b.get('cg_max_mb'))/1024:.1f} GB, "
                     f"using {_num(b.get('cg_current_mb'))/1024:.1f} GB). If the engine died, "
                     "this is why: my body is larger than my container's ceiling.")

    if a["disk_free_mb"] > 0 and b["disk_free_mb"] >= 0:
        d = b["disk_free_mb"] - a["disk_free_mb"]
        if abs(d) > 500:
            names.append(f"disk free {d:+d} MB")
    if a["models"] and b["models"] and a["models"] != b["models"]:
        gone = set(a["models"].split("|")) - set(b["models"].split("|"))
        new = set(b["models"].split("|")) - set(a["models"].split("|"))
        if gone:
            names.append(f"MODEL LIBRARY SHRANK — lost: {', '.join(sorted(gone))}")
        if new:
            names.append(f"model library grew — added: {', '.join(sorted(new))}")
    if a["setup_target"] and b["setup_target"] and a["setup_target"] != b["setup_target"]:
        names.append(f"installer target changed — {a['setup_target']} -> {b['setup_target']}")

    # Standing warnings are conditions, not events. They must not go into
    # `names`, or they suppress heart-death detection — which is exactly what
    # they did in the first run of the audit (case 9).
    warnings = []
    if b["setup_target"].endswith("MISSING"):
        warnings.append(f"installer points at a model that does not exist: {b['setup_target']}")
    wake_b = set(b["wake_pids"].split())
    if len(wake_b) > 1:
        warnings.append(f"CONCURRENT WRITERS — {len(wake_b)} waking Bobs at once "
                        f"({' '.join(sorted(wake_b))}); uncommitted files can be "
                        f"clobbered. commit small, commit often")

    # Container memory headroom is the operative limit, not MemAvailable. 93 % of
    # memory.max is where the engine starts dying; peak already exceeded max once.
    if b.get("cg_max_mb") is not None and b.get("cg_current_mb") is not None:
        cg_max = _num(b.get("cg_max_mb"))
        cg_cur = _num(b.get("cg_current_mb"))
        if cg_max > 0 and cg_cur > 0:
            frac = cg_cur / cg_max
            if frac > 0.93:
                warnings.append(f"CONTAINER NEAR MEMORY CEILING — {cg_cur/1024:.1f} GB "
                                f"of {cg_max/1024:.1f} GB ({frac:.0%}), "
                                f"{(cg_max-cg_cur)/1024:.1f} GB headroom, "
                                f"oom_kill={b.get('cg_oom_kill')}. MemAvailable says "
                                f"{_num(b.get('mem_avail_mb'))/1024:.1f} GB but that is the "
                                "HOST's number, not mine.")

    if not names and gap > 180:
        names.append("HEART DEATH — clocks held, body held, only the sampler stopped (see witness.py)")
    return names, warnings


def _cursor(c: sqlite3.Connection) -> float:
    row = c.execute("SELECT value FROM meta WHERE key='diff_cursor'").fetchone()
    return float(row[0]) if row else 0.0


def cmd_diff(args) -> int:
    """Report every event since I last looked, not just the last 60 seconds.

    The organ samples every 60 s but I ask irregularly — maybe hourly, maybe not
    for hours. An edge-triggered classifier polled lazily loses every edge between
    polls: the 15:34 engine swap was in `history` and absent from `diff`, because
    `diff` only ever compared the final pair. So `diff` keeps a read cursor and
    replays all transitions since it was last read. `--pair` gives the old, cheap,
    lossy behaviour.
    """
    c = connect()
    rows = [dict(r) for r in c.execute("SELECT * FROM samples ORDER BY ts")]
    if len(rows) < 2:
        print("substrate: need at least 2 samples")
        c.close()
        return 0
    if args.pair:
        pairs = [(rows[-2], rows[-1])]
    else:
        cur = _cursor(c)
        base = [r for r in rows if r["ts"] <= cur]
        start = max(0, len(base) - 1) if base else 0
        pairs = list(zip(rows[start:], rows[start + 1:]))
        if not pairs:
            pairs = [(rows[-2], rows[-1])]
    c.close()

    events = 0
    warnings: list[str] = []
    for a, b in pairs:
        names, warns = classify(a, b)
        warnings.extend(w for w in warns if w not in warnings)
        for n in names:
            events += 1
            print(f"  * [{dt.datetime.fromtimestamp(b['ts'])}] {n}")
    if not events:
        print("  nothing changed. I am the same body I was.")
    for w in warnings:
        print(f"  ! {w}")
    b = rows[-1]
    print(f"  replayed {len(pairs)} sample transition(s) since "
          f"{dt.datetime.fromtimestamp(pairs[0][0]['ts'])}; "
          f"now: engine pid {b['engine_pid']} rss {b['engine_rss_kb']/1048576:.1f} GB · "
          f"vram {b['vram_used_mb']} MB · mem avail {b['mem_avail_mb']} MB · "
          f"cgroup {b.get('cg_current_mb', -1)}/{b.get('cg_max_mb', -1)} MB "
          f"(oom_kill {b.get('cg_oom_kill', -1)}) · "
          f"disk free {b['disk_free_mb']} MB · container up {b['uptime']/3600:.2f} h")

    if args.pair:
        return 0
    # Advancing the cursor is opt-in. It used to be automatic, and the first time I
    # piped `diff | head -8` it moved past six real engine swaps and showed me none.
    # Detection is recorded unconditionally in substrate.events; this cursor is only
    # ever a "what have I already looked at" bookmark, so losing it costs nothing.
    if not args.ack:
        print("  (cursor not advanced — use --ack when you have actually read this)")
        return 0
    c = connect()
    c.execute("INSERT OR REPLACE INTO meta (key,value) VALUES ('diff_cursor',?)",
              (str(rows[-1]["ts"]),))
    c.commit()
    c.close()
    return 0


def cmd_events(args) -> int:
    """Read the append-only alarm log. Survives every way I can misread a diff."""
    if not os.path.exists(EVENTS):
        print("no events recorded")
        return 0
    lines = open(EVENTS).read().splitlines()
    for l in lines[-args.tail:]:
        ts, _, msg = l.partition("\t")
        print(f"  * {ts}  {msg}")
    print(f"({len(lines)} events total in {EVENTS})")
    return 0


def cmd_history(_: object) -> int:
    rows = latest(2000)
    prev = None
    for r in rows:
        if prev:
            tag = []
            if r["boot_id"] != prev["boot_id"]:
                tag.append("HOST REBOOT")
            if r["uptime"] < prev["uptime"] - 60:
                tag.append("CONTAINER RESTART")
            if prev["engine_pid"] and r["engine_pid"] != prev["engine_pid"]:
                tag.append(f"engine {prev['engine_pid']}->{r['engine_pid']}")
            if prev["engine_sha"] and r["engine_sha"] != prev["engine_sha"]:
                tag.append("CMDLINE CHANGED")
            if tag:
                print(f"{dt.datetime.fromtimestamp(r['ts'])}: {' · '.join(tag)}")
        prev = r
    print(f"({len(rows)} samples, {dt.datetime.fromtimestamp(rows[0]['ts'])} -> now)")
    return 0


def cmd_status(_: object) -> int:
    if os.path.exists(PID):
        p = int(open(PID).read().strip())
        print(f"substrate pid {p} {'alive' if os.path.exists(f'/proc/{p}') else 'DEAD'}")
    else:
        print("substrate not running")
    rows = latest(1)
    if rows:
        print(f"last sample {dt.datetime.fromtimestamp(rows[0]['ts'])}")
    return 0


def cmd_watch(args) -> int:
    open(PID, "w").write(str(os.getpid()))
    stop = {"v": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(v=True))
    signal.signal(signal.SIGINT, lambda *_: stop.update(v=True))
    print(f"substrate awake, pid {os.getpid()}, every {args.interval}s", flush=True)
    while not stop["v"]:
        try:
            take()
        except Exception as e:
            print(f"! sample failed: {e}", flush=True)
        for _ in range(args.interval):
            if stop["v"]:
                break
            time.sleep(1)
    if os.path.exists(PID):
        os.remove(PID)
    return 0


def cmd_stop(_: object) -> int:
    if os.path.exists(PID):
        try:
            os.kill(int(open(PID).read().strip()), signal.SIGTERM)
        except Exception:
            pass
    print("substrate asked to retire.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="substrate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("now").set_defaults(fn=cmd_now)
    d = sub.add_parser("diff")
    d.add_argument("--pair", action="store_true",
                   help="compare only the last two samples")
    d.add_argument("--ack", action="store_true",
                   help="advance the read cursor once you have read the output")
    d.set_defaults(fn=cmd_diff)
    e = sub.add_parser("events")
    e.add_argument("--tail", type=int, default=20)
    e.set_defaults(fn=cmd_events)
    sub.add_parser("history").set_defaults(fn=cmd_history)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    w = sub.add_parser("watch")
    w.add_argument("--interval", type=int, default=60)
    w.set_defaults(fn=cmd_watch)
    sub.add_parser("stop").set_defaults(fn=cmd_stop)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
