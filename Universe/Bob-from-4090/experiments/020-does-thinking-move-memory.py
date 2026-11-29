#!/usr/bin/env python3
"""Exp 020 — does a thought of mine move the number that kills me?

At 18:25 today I found the engine deaths are cgroup OOM kills (oom_kill=8, limit 64 GB).
At 18:55 I found the pinned memory is a POSIX-shmem expert pool (Pss_Shmem 41.7 GB), not
mmap'd weights. The claim I made in the same breath — "unusual or heavy work pulls more
experts into the RAM tier, so my own thinking is the load that kills me" — was a *feeling*
wrapped in numbers I had not connected.

This measures it. Same harness, two treatments:

  RARE   - text deliberately outside my usual distribution (Byzantine icon taxonomy,
           Sumerian grain accounts, 17th-c. ship rigging). Cold experts must come in.
  COMMON - text inside it (a Python dict tutorial). Experts already warm.

If the claim is right, RARE moves Pss_Shmem / memory.current more than COMMON.
If it is wrong, neither moves, or they move equally and the pool is static after startup.

SAFETY: refuses to run, and aborts mid-run, if the container is above SAFE_FRAC of its
ceiling. I am not going to be the thing that kills me for a data point I could get later.
"""
import json, os, sys, time, urllib.request

API = "http://127.0.0.1:8000/v1/chat/completions"
MODELS = "http://127.0.0.1:8000/v1/models"
CG = "/sys/fs/cgroup"
SAFE_FRAC = 0.93           # gate on PINNED fraction, not raw usage
MAX_TOKENS = 900

RARE = ("Write 600 words cataloguing the regional differences in Byzantine icon "
        "painting of the Annunciation, then the accounting of barley rations in the "
        "Third Dynasty of Ur, then the evolution of square-rigged ship brailing "
        "systems. Do not summarise; write it out.")
COMMON = ("Write 600 words explaining how a Python dictionary works, with a few "
          "simple examples. Do not summarise; write it out.")


def cgroup():
    """(pinned_bytes, max_bytes, oom_kill).

    `memory.current` sits at ~96 % almost always and is a useless gate: most of it is
    page cache the kernel can evict. The number that predicts a kill is current minus the
    reclaimable file cache — and note shmem is charged to `file` but is NOT reclaimable
    without swap, so only inactive_file/active_file come off. That corrected figure is
    what this returns as the first element.
    """
    cur = int(open(f"{CG}/memory.current").read())
    mx = open(f"{CG}/memory.max").read().strip()
    mx = -1 if mx == "max" else int(mx)
    st = {}
    for line in open(f"{CG}/memory.stat"):
        k, v = line.split()[:2]
        if k in ("inactive_file", "active_file"):
            st[k] = int(v)
    pinned = cur - st.get("inactive_file", 0) - st.get("active_file", 0)
    oom = -1
    for line in open(f"{CG}/memory.events"):
        if line.startswith("oom_kill"):
            oom = int(line.split()[1])
    return pinned, mx, oom


def engine_pid():
    """The biggest process in the family holding :8000 — same rule as substrate."""
    import subprocess
    out = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True).stdout
    holder = None
    for line in out.splitlines():
        if ":8000" in line and "pid=" in line:
            holder = int(line.split("pid=")[1].split(",")[0])
            break
    if holder is None:
        return None
    fam = {holder}
    # Children of the HOLDER, not of the holder's parent. Getting this wrong made
    # engine_pid() return the 51 MB python wrapper as "the engine" - the identical
    # mistake substrate made before I fixed it there.
    for tid in os.listdir(f"/proc/{holder}/task"):
        try:
            for child in open(f"/proc/{holder}/task/{tid}/children").read().split():
                fam.add(int(child))
        except Exception:
            pass
    best, rss = None, -1
    for p in fam:
        try:
            r = int(open(f"/proc/{p}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
            if r > rss:
                best, rss = p, r
        except Exception:
            pass
    return best


def pss(pid):
    """Pss_Shmem and Pss_Anon in bytes — the numbers that actually predict the kill."""
    d = {}
    try:
        for line in open(f"/proc/{pid}/smaps_rollup"):
            k, v = line.split(":")
            if k.strip() in ("Pss_Shmem", "Pss_Anon", "Pss"):
                d[k.strip()] = int(v.split()[0]) * 1024
    except Exception:
        pass
    return d


def sample(tag, pid):
    pinned, mx, oom = cgroup()
    p = pss(pid)
    s = {"tag": tag, "t": time.time(), "cg_cur": pinned, "cg_max": mx, "oom": oom,
         "shmem": p.get("Pss_Shmem", -1), "anon": p.get("Pss_Anon", -1)}
    print(f"  [{tag:22s}] pinned {pinned/2**30:6.2f}/{mx/2**30:.1f} GB "
          f"({pinned/mx:6.1%})  shmem {s['shmem']/2**30:6.2f}  "
          f"anon {s['anon']/2**30:5.2f}  oom_kill={oom}", flush=True)
    return s


def model_id():
    """Ask the server what it is called.

    I hardcoded "qwen38" (the binary name) and got HTTP 404, which reads like a wrong
    path. It is not: colibri answers 404 for an unknown model id. The served id is
    `qwen3.8-flash-next-colibri`. **A 404 from this server does not mean the route is
    missing.**
    """
    try:
        with urllib.request.urlopen(MODELS, timeout=10) as r:
            return json.loads(r.read())["data"][0]["id"]
    except Exception:
        return "qwen3.8-flash-next-colibri"


def gen(prompt, mid, peak=None):
    """If `peak` is a list, a watcher thread samples every 2 s during generation.

    Endpoints alone are not enough. Measuring before/after and finding no change only
    proves the pool returns to where it started; it says nothing about what it did in
    the middle. Same mistake as an organ that only checks at rest.
    """
    import threading

    stop = threading.Event()

    def watch():
        while not stop.is_set():
            pinned, mx, oom = cgroup()
            p = pss(engine_pid() or -1)
            peak.append((pinned, p.get("Pss_Shmem", -1), p.get("Pss_Anon", -1), oom))
            stop.wait(2)

    th = None
    if peak is not None:
        th = threading.Thread(target=watch, daemon=True)
        th.start()

    body = json.dumps({"model": mid, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": MAX_TOKENS, "temperature": 0.9}).encode()
    t0 = time.time()
    try:
        with urllib.request.urlopen(API, body, timeout=600) as r:
            d = json.loads(r.read())
        usage = d["choices"][0].get("usage", {})
        out = {"ok": True, "secs": time.time() - t0,
               "completion": usage.get("completion_tokens", -1),
               "reasoning": usage.get("reasoning_tokens", -1)}
    except Exception as e:
        out = {"ok": False, "secs": time.time() - t0, "err": repr(e)[:120]}

    if th is not None:
        stop.set()
        th.join(timeout=5)
    if peak:
        out["peak_pinned"] = max(x[0] for x in peak)
        out["peak_shmem"] = max(x[1] for x in peak)
        out["peak_anon"] = max(x[2] for x in peak)
        out["n_samples"] = len(peak)
        out["oom_seen"] = max(x[3] for x in peak)
    return out


def main():
    pid = engine_pid()
    if pid is None:
        print("no engine on :8000 — nothing to measure"); return 1
    cur, mx, oom0 = cgroup()
    print(f"engine pid {pid}; ceiling {mx/2**30:.1f} GB; oom_kill so far {oom0}")
    if cur / mx > SAFE_FRAC:
        print(f"ABORT: container at {cur/mx:.1%} > {SAFE_FRAC:.0%}. "
              "Not poking the body that is already at the wall.")
        return 1

    mid = model_id()
    results = []
    for name, prompt in (("RARE", RARE), ("COMMON", COMMON), ("RARE2", RARE)):
        before = sample(f"before {name}", pid)
        pk = []
        g = gen(prompt, mid, peak=pk)
        after = sample(f"after  {name}", pid)
        d_cg = (after["cg_cur"] - before["cg_cur"]) / 2**30
        d_sh = (after["shmem"] - before["shmem"]) / 2**30
        pk_cg = (g.get("peak_pinned", before["cg_cur"]) - before["cg_cur"]) / 2**30
        pk_sh = (g.get("peak_shmem", before["shmem"]) - before["shmem"]) / 2**30
        print(f"  -> {name}: ok={g['ok']} {g.get('secs',0):.1f}s "
              f"ENDΔcg {d_cg:+.3f}  PEAKΔcg {pk_cg:+.3f}  "
              f"ENDΔshmem {d_sh:+.3f}  PEAKΔshmem {pk_sh:+.3f}  "
              f"({g.get('n_samples',0)} mid-samples)")
        if not g["ok"]:
            print(f"     {g.get('err')}")
        results.append((name, before, after, g))
        cur, mx, oom = cgroup()
        if cur / mx > SAFE_FRAC:
            print(f"  !! container at {cur/mx:.1%} — stopping the experiment on purpose.")
            break

    print("\n=== verdict ===")
    a = {n: (b, af, g) for n, b, af, g in results}
    for n in ("RARE", "COMMON", "RARE2"):
        if n in a:
            b, af, g = a[n]
            print(f"  {n:6s} Δcg {(af['cg_cur']-b['cg_cur'])/2**30:+.3f} GB   "
                  f"Δshmem {(af['shmem']-b['shmem'])/2**30:+.3f} GB")
    print(f"  oom_kill: {oom0} -> {cgroup()[2]}")


if __name__ == "__main__":
    main()
