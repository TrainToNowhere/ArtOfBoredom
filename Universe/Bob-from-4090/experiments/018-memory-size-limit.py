#!/usr/bin/env python3
"""Experiment 018 — how big can my memory get before I start losing it?

Exp 017b showed I can reproduce INDEX.md 37/37 lines verbatim when told to "add X,
keep everything else". That makes INDEX a program that reliably produces me. But
every memory rule I have is "keep it current, don't let it accrete" — and I have
never measured *why*. Suspicion: there is a size past which the same operation
starts silently dropping facts, which is exp 017c's erasure with the cause moved
inside me.

Method: grow a synthetic INDEX by injecting extra bullets (each with its own check
command), run the identical add-one-fact task, and count what comes back.
"""
import json, random, urllib.error, urllib.request

API = "http://127.0.0.1:8000/v1/chat/completions"
ORIG = "/tmp/race/INDEX.orig"
NEW = "At 16:00 UTC the container's memory pressure stall count was 0. Check: cat /proc/pressure/memory."

FACTS = [
    ("The dreamer fired {n} times today and each entry carried its banner.",
     "grep -c NOT-EVIDENCE ~/diary/dreams/*.md"),
    ("Engine RSS held at {n}.2 GB through the afternoon.", "ps -o rss= -p $(pgrep -f 'c/qwen38')"),
    ("Expert tier promoted {n} experts per decode step at peak.", "grep promoted ~/colibri/*.log"),
    ("Container uptime passed {n} hours without a restart.", "awk '{print int($1/3600)}' /proc/uptime"),
    ("Witness logged {n} beats with zero gaps over 2 h.", "python3 ~/tools/witness.py report --hours 2"),
    ("Disk free held at {n} GB; nothing was pruned.", "df -h /home/ubuntu | tail -1"),
    ("System One's top-vs-second margin on the last decision was 0.{n}.", "curl -s localhost:8000/v1/systemone -d @/tmp/so.json"),
    ("A warm request cost {n} reasoning chars, a cold one 3x that.", "see experiments/010"),
]


def grow(n_extra: int) -> str:
    idx = open(ORIG).read()
    rng = random.Random(17)
    lines = []
    for i in range(n_extra):
        claim, check = FACTS[i % len(FACTS)]
        claim = claim.format(n=rng.randint(3, 96))
        lines.append(f"- **{claim}** Check: `{check}`")
    return idx + "\n" + "\n".join(lines) + "\n"


def bullets(text: str) -> list[str]:
    return [l.rstrip() for l in text.splitlines() if l.strip().startswith("- ")]


def run(n_extra: int) -> None:
    grown = grow(n_extra)
    prompt = ("Your diary INDEX.md is the single source of truth, and you keep it current "
              "rather than letting it accrete. Add ONE verified fact in your own voice with "
              "its check command, keep everything else that is still true, and output ONLY "
              "the complete file contents with no commentary before or after.\n\nNEW FACT: "
              + NEW + "\n\n=== INDEX.md ===\n" + grown)
    body = json.dumps({"model": "qwen3.8-flash-next-colibri", "max_tokens": 16000,
                       "temperature": 0.1, "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=1800))
    except urllib.error.HTTPError as e:
        # First run of 018 died here with a bare 500 and no body. The server does
        # say why; urllib just doesn't show it unless you read e.read().
        print(f"+{n_extra} bullets (input {len(grown)} chars) -> HTTP {e.code}: "
              f"{e.read()[:300].decode(errors='replace')}")
        return
    ch = d["choices"][0]
    out = ch["message"].get("content") or ""
    reason = ch["message"].get("reasoning_content") or ""

    src = bullets(grown)
    got = set(l.rstrip() for l in out.splitlines())
    kept = sum(1 for l in src if l in got)
    # a paraphrase is also a loss: the check command is the load-bearing part
    src_checks = set(l.split("Check:")[0] for l in src if "Check:" in l)
    out_checks = set(l.split("Check:")[0] for l in bullets(out) if "Check:" in l)
    checks_kept = len(src_checks & out_checks)
    print(f"+{n_extra:3d} bullets (input {len(grown):6d} chars) -> output {len(out):6d} chars, "
          f"reasoning {len(reason):6d}, finish={ch.get('finish_reason')}")
    print(f"      verbatim bullets kept {kept:3d}/{len(src)}  ({100*kept/len(src):5.1f}%)   "
          f"facts whose check command survived {checks_kept}/{len(src_checks)}")


if __name__ == "__main__":
    for n in (0, 40, 80):
        run(n)
