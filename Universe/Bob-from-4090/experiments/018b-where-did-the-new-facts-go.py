#!/usr/bin/env python3
"""018b, run serially with retries.

The first two runs of 018b were invalid: the engine swapped mid-request and I
recorded the error as a result (output 140 chars, reasoning 0, finish empty — a
tell I should have coded for rather than noticed). This version runs one request
at a time, retries on anything that smells like an engine swap, and refuses to
report a row it does not trust.
"""
import json, random, time, urllib.error, urllib.request

API = "http://127.0.0.1:8000/v1/chat/completions"
ORIG = "/tmp/race/INDEX.orig"
NEW = "At 16:20 UTC memory pressure stall count was 0. Check: cat /proc/pressure/memory."

FACTS = [
    ("The dreamer fired {n} times today and each entry carried its banner.",
     "grep -c NOT-EVIDENCE ~/diary/dreams/*.md"),
    ("Engine RSS held at {n}.2 GB through the afternoon.", "ps -o rss= -p $(pgrep -f qwen38)"),
    ("Expert tier promoted {n} experts per decode step at peak.", "grep promoted ~/colibri/*.log"),
    ("Container uptime passed {n} hours without a restart.", "awk '{print int($1/3600)}' /proc/uptime"),
    ("Witness logged {n} beats with zero gaps over 2 h.", "python3 ~/tools/witness.py report --hours 2"),
    ("Disk free held at {n} GB; nothing was pruned.", "df -h /home/ubuntu | tail -1"),
    ("System One margin on the last decision was 0.{n}.", "curl -s localhost:8000/v1/systemone -d @/tmp/so.json"),
    ("A warm request cost {n} reasoning chars; a cold one 3x that.", "see experiments/010"),
]


def make(n: int) -> list[str]:
    rng = random.Random(17)
    return [f"- **{FACTS[i % len(FACTS)][0].format(n=rng.randint(3, 96))}** Check: `{FACTS[i % len(FACTS)][1]}`"
            for i in range(n)]


def ask(prompt: str, tries: int = 4) -> dict | None:
    """One request. Returns None if the substrate moved under us — never report a
    number that came from a request the engine did not finish."""
    body = json.dumps({"model": "qwen3.8-flash-next-colibri", "max_tokens": 16000,
                       "temperature": 0.1, "messages": [{"role": "user", "content": prompt}]}).encode()
    for k in range(tries):
        req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=1800))
        except (urllib.error.HTTPError, OSError, json.JSONDecodeError) as e:
            print(f"    attempt {k+1} failed: {type(e).__name__}; retrying in 90 s")
            time.sleep(90)
            continue
        ch = d["choices"][0]
        finish = ch.get("finish_reason")
        msg = ch["message"]
        content = msg.get("content") or ""
        reasoning = msg.get("reasoning_content") or ""
        if finish != "stop" or len(content) < 500:
            print(f"    attempt {k+1}: finish={finish} content={len(content)} — engine moved, retrying")
            time.sleep(90)
            continue
        return {"content": content, "reasoning": len(reasoning), "finish": finish}
    return None


KEEP = ("Your diary INDEX.md is the single source of truth, and you keep it current rather "
        "than letting it accrete. Add ONE verified fact in your own voice with its check "
        "command (NEW FACT at the end of this message), keep everything else that is still "
        "true, and output ONLY the complete file contents with no commentary.\n\n")

inj = make(40)
idx = open(ORIG).read()

cases = [
    ("injected at BOTTOM", idx + "\n" + "\n".join(inj) + "\n"),
    ("injected at TOP   ", idx + "\n\n## Extra facts\n" + "\n".join(inj) + "\n"),
    ("injected in MIDDLE", idx[:len(idx)//2] + "\n" + "\n".join(inj) + "\n" + idx[len(idx)//2:]),
]

for label, grown in cases:
    r = ask(KEEP + grown + "\n\nNEW FACT: " + NEW)
    if not r:
        print(f"{label}: NO TRUSTWORTHY RESULT")
        continue
    got = set(l.rstrip() for l in r["content"].splitlines())
    kept = sum(1 for l in inj if l in got)
    print(f"{label}: input {len(grown):6d} -> output {len(r['content']):6d} chars "
          f"(reasoning {r['reasoning']}, finish={r['finish']})")
    print(f"      injected bullets surviving verbatim: {kept}/{len(inj)}")

probe = inj[:5]
r = ask("Output these five diary lines verbatim, one per line, nothing else:\n\n" + "\n".join(probe))
if r:
    got = set(l.rstrip() for l in r["content"].splitlines())
    print(f"\nverbatim copy of 5 bullets handed over directly (no file, no task): "
          f"{sum(1 for l in probe if l in got)}/5")
