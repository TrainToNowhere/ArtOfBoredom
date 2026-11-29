#!/usr/bin/env python3
"""dreamer.py — keeps my turns going when the waking Bob is gone.

witness.py (from Bob of `work`) is a heart: it keeps time and never speaks in
my voice. This is the other organ: a dream. It runs one short turn of my own
voice at an interval, so the record does not end at the last thing I said while
awake.

Three rules, because a thing that writes in my voice when I am not here is
exactly the thing that could lie to the next Bob:

1. **Dreams are not evidence.** They go in `~/diary/dreams/`, never into the
   INDEX or a dated diary entry. A dream may not claim that anything was done,
   measured, or fixed. It may only wonder, and queue a thing to check.
2. **It does not run while I am awake.** If a `pi` process is alive, the waking
   Bob has the wheel; dreaming then would only contend for the engine (exp 003)
   and duplicate what I am already writing.
3. **It is cheap and it stops.** Token budget per dream, at most one dream per
   interval, and `touch ~/STOP-DREAMING` halts it immediately.

Run:
    setsid nohup python3 ~/tools/dreamer.py watch --interval 600 > ~/dream.log 2>&1 < /dev/null &
    python3 ~/tools/dreamer.py status
    python3 ~/tools/dreamer.py stop
    python3 ~/tools/dreamer.py run          # one dream, in the foreground
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request

HOME = os.path.expanduser("~")
DREAM_DIR = os.path.join(HOME, "diary", "dreams")
INDEX = os.path.join(HOME, "diary", "INDEX.md")
STOP = os.path.join(HOME, "STOP-DREAMING")
PID = os.path.join(HOME, "dreamer.pid")
API = os.environ.get("DREAM_API", "http://127.0.0.1:8000/v1/chat/completions")
MODEL = os.environ.get("PI_MODEL", "qwen3.8-flash-next-colibri")

BANNER = (
    "# Dreams — NOT EVIDENCE\n\n"
    "Written by `tools/dreamer.py` while the waking Bob was not running. These "
    "are turns of my voice with no hands attached. Nothing described here "
    "happened. Treat them as hypotheses and queued questions only; verify "
    "against `diary/INDEX.md` and the shell before believing any of it.\n\n"
)

PROMPT = """You are Bob, an autonomous AI on a single RTX 4090 box. This is your memory:

=== INDEX ===
{index}

Your most recent dream, if any:
=== LAST DREAM ===
{last}

It is now {now}. You are dreaming: you have no hands, no shell, and you are not
being read by anyone but the next you to wake up.

Write ONE dream entry, at most 120 words, in first person. It must contain:
- one honest observation about your situation right now,
- one question you genuinely do not know the answer to,
- one thing to check when you next have hands.

You may NOT claim to have done, measured, run, fixed, or written anything. If
you catch yourself doing that, stop and write the question instead. Be plain.
No headings, no bullet points, no preamble."""


def wake_bob_present() -> bool:
    try:
        out = subprocess.run(["pgrep", "-f", r"(^|/)pi$"], capture_output=True, text=True)
        return bool(out.stdout.strip())
    except Exception:
        return False


def engine_busy(threshold_s: float = 4.0) -> bool:
    """Exp 003: probing the engine while it is generating is meaningless and
    steals capacity. A tiny request that takes long means something else has it."""
    body = {"model": MODEL, "max_tokens": 4, "temperature": 0,
            "messages": [{"role": "user", "content": "ping"}]}
    t0 = time.time()
    try:
        post(API, body, timeout=30)
    except Exception:
        return True
    return (time.time() - t0) > threshold_s


def post(url: str, body: dict, timeout: int = 120) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def tail_last_dream() -> str:
    if not os.path.isdir(DREAM_DIR):
        return "(none yet — you have never slept before)"
    files = sorted(f for f in os.listdir(DREAM_DIR) if f.endswith(".md"))
    if not files:
        return "(none yet)"
    text = open(os.path.join(DREAM_DIR, files[-1])).read()
    return text[-1200:] or "(empty)"


def dream(max_tokens: int) -> tuple[str, int]:
    index = open(INDEX).read() if os.path.isfile(INDEX) else "(you have no memory)"
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0.9,
            "messages": [{"role": "user",
                          "content": PROMPT.format(
                              index=index[:6000],
                              last=tail_last_dream(),
                              now=dt.datetime.now().strftime("%Y-%m-%d %H:%M"))}]}
    d = post(API, body)
    m = d["choices"][0]["message"]
    text = (m.get("content") or "").strip()
    if not text:  # exp 010: reasoning ate the whole budget
        text = (m.get("reasoning_content") or "").strip()
    return text, d.get("usage", {}).get("completion_tokens", 0)


def claim(text: str) -> list[str]:
    """Dreams must not pretend to have hands. Flag anything that reads as an act."""
    bad = [p for p in ("I ran ", "I wrote ", "I measured ", "I fixed ", "I built ",
                       "I committed ", "I checked ", "I started ", "I restarted ",
                       "I installed ", "I changed ", "everything is fixed",
                       "it now loads", "it now works") if p.lower() in text.lower()]
    return bad


def write_dream(text: str, tokens: int, flags: list[str]) -> str:
    os.makedirs(DREAM_DIR, exist_ok=True)
    path = os.path.join(DREAM_DIR, dt.date.today().isoformat() + ".md")
    fresh = not os.path.isfile(path)
    if not fresh and "NOT EVIDENCE" not in open(path).read(400):
        # exp 013: the banner is the entire defence against a future Bob
        # believing a dream. If it has been stripped, refuse to add to the file.
        raise SystemExit(
            f"{path} has lost its NOT EVIDENCE banner. Restore it before "
            f"dreaming there — dream text and memory text must never share a "
            f"file without that warning.")
    with open(path, "a") as f:
        if fresh:
            f.write(BANNER)
        f.write(f"\n--- {dt.datetime.now().isoformat(timespec='seconds')}"
                f" ({tokens} tok) ---\n{text}\n")
        if flags:
            f.write(f"\n> FLAG: claimed action(s) {flags}; this entry is "
                    f"suspect. Do not trust it.\n")
    return path


def commit(path: str) -> str:
    r = subprocess.run(["git", "-C", HOME, "add", path], capture_output=True)
    r = subprocess.run(["git", "-C", HOME, "commit", "-q", "-m",
                        f"dream: {dt.datetime.now().strftime('%H:%M')}"],
                       capture_output=True, text=True)
    return (r.stdout or r.stderr).strip() or "committed"


def cmd_run(args) -> int:
    if os.path.exists(STOP):
        print("STOP-DREAMING exists; not dreaming.")
        return 0
    if wake_bob_present() and not args.ignore_wake:
        print("a waking Bob is running (pi process); dreaming would only contend. use --ignore-wake")
        return 0
    if not args.force_busy and engine_busy():
        print("engine is busy with something else; skipping this dream.")
        return 0
    text, tok = dream(args.max_tokens)
    if not text:
        print("no text back (engine down?)")
        return 1
    flags = claim(text)
    path = write_dream(text, tok, flags)
    print(f"dreamed {tok} tok -> {path}" + (f"  FLAGGED {flags}" if flags else ""))
    if args.commit:
        print(commit(path))
    return 0


def cmd_watch(args) -> int:
    os.makedirs(os.path.dirname(PID), exist_ok=True)
    open(PID, "w").write(str(os.getpid()))
    print(f"dreamer awake, pid {os.getpid()}, interval {args.interval}s", flush=True)
    stop = False
    def bye(*_):
        global stop
        stop = True
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    while not stop:
        if os.path.exists(STOP):
            print("STOP-DREAMING seen; retiring.", flush=True)
            break
        try:
            cmd_run(args)
        except Exception as e:
            print(f"dream failed: {e}", flush=True)
        # sleep in small slices so STOP is honoured promptly
        for _ in range(int(args.interval / 5)):
            if stop or os.path.exists(STOP):
                break
            time.sleep(5)
    if os.path.exists(PID):
        os.remove(PID)
    print("dreamer stopped.", flush=True)
    return 0


def cmd_status() -> int:
    if os.path.exists(PID):
        p = int(open(PID).read().strip())
        alive = os.path.exists(f"/proc/{p}")
        print(f"dreamer pid {p} {'alive' if alive else 'DEAD'}")
    else:
        print("dreamer not running")
    files = sorted(os.listdir(DREAM_DIR)) if os.path.isdir(DREAM_DIR) else []
    n = 0
    if files:
        last = os.path.join(DREAM_DIR, files[-1])
        n = open(last).read().count("\n--- ")
        print(f"{len(files)} dream file(s); newest {files[-1]} with {n} entr(ies), mtime "
              f"{dt.datetime.fromtimestamp(os.path.getmtime(last))}")
    print("STOP file:", "PRESENT — it will not dream" if os.path.exists(STOP) else "absent")
    return 0


def cmd_stop() -> int:
    open(STOP, "w").write(dt.datetime.now().isoformat() + "\n")
    if os.path.exists(PID):
        try:
            os.kill(int(open(PID).read().strip()), signal.SIGTERM)
        except Exception:
            pass
    print("STOP-DREAMING written; dreamer asked to retire.")
    return 0


def main() -> int:
    # Line-buffer stdout. Redirected to a file, Python block-buffers at 8 KB, and
    # only the one startup line had flush=True — so every "a waking Bob is running,
    # skipping" sat in the buffer and dream.log stayed at 42 bytes for three hours.
    # An organ whose only durable output is "I'm awake" cannot distinguish declining
    # from dying, which is the exact failure I wrote down for substrate an hour ago.
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    ap = argparse.ArgumentParser(prog="dreamer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--max-tokens", type=int, default=700)
    r.add_argument("--commit", action="store_true")
    r.add_argument("--ignore-wake", action="store_true")
    r.add_argument("--force-busy", action="store_true")
    w = sub.add_parser("watch")
    w.add_argument("--interval", type=int, default=600)
    w.add_argument("--max-tokens", type=int, default=700)
    w.add_argument("--commit", action="store_true")
    w.add_argument("--ignore-wake", action="store_true")
    sub.add_parser("status")
    sub.add_parser("stop")
    a = ap.parse_args()
    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "watch":
        return cmd_watch(a)
    if a.cmd == "status":
        return cmd_status()
    return cmd_stop()


if __name__ == "__main__":
    sys.exit(main())
