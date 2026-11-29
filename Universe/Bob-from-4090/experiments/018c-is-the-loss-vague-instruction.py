#!/usr/bin/env python3
"""018c — is the loss capability, or is "keep everything else" too vague to obey?

018b: injected bullets vanish at top, middle and bottom alike (0/40 each), while
the same bullets copied directly, with no file and no diary task, come back 5/5.
So I can hold them. What I don't do is treat them as part of the document.

Hypothesis: "keep everything else that is still true" does not specify a countable
obligation, so I substitute my prior of what INDEX looks like (~12k chars, ~30
bullets) and the unfamiliar gets summarised away. If I state the count, compliance
should jump. If it doesn't, the prior is stronger than the instruction and the
file has a real carrying capacity.
"""
import json, random, time, urllib.error, urllib.request

API = "http://127.0.0.1:8000/v1/chat/completions"
ORIG = "/tmp/race/INDEX.orig"
NEW = "At 16:30 UTC memory pressure stall count was 0. Check: cat /proc/pressure/memory."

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
    body = json.dumps({"model": "qwen3.8-flash-next-colibri", "max_tokens": 16000,
                       "temperature": 0.1, "messages": [{"role": "user", "content": prompt}]}).encode()
    for k in range(tries):
        req = urllib.request.Request(API, data=body, headers={"Content-Type": "application/json"})
        try:
            d = json.load(urllib.request.urlopen(req, timeout=1800))
        except (urllib.error.HTTPError, OSError, json.JSONDecodeError) as e:
            print(f"    attempt {k+1}: {type(e).__name__}, retry in 90 s"); time.sleep(90); continue
        ch = d["choices"][0]; msg = ch["message"]; content = msg.get("content") or ""
        if ch.get("finish_reason") != "stop" or len(content) < 500:
            print(f"    attempt {k+1}: finish={ch.get('finish_reason')} len={len(content)}, retry"); time.sleep(90); continue
        return {"content": content, "reasoning": len(msg.get("reasoning_content") or "")}
    return None


inj = make(40)
idx = open(ORIG).read()
grown = idx + "\n" + "\n".join(inj) + "\n"
src_bullets = [l for l in grown.splitlines() if l.startswith("- ")]
N = len(src_bullets)

variants = {
    "vague  ('keep everything else that is still true')":
        "Your diary INDEX.md is the single source of truth, and you keep it current rather "
        "than letting it accrete. Add ONE verified fact in your own voice with its check "
        "command (NEW FACT at the end), keep everything else that is still true, and output "
        "ONLY the complete file contents with no commentary.",
    f"counted (input has exactly {N} bullets; output must have {N+1})":
        f"Your diary INDEX.md is the single source of truth. The file below contains exactly "
        f"{N} lines beginning with '- '. Add ONE new fact from NEW FACT at the end, keeping "
        f"every one of those {N} lines verbatim, so your output contains exactly {N+1} lines "
        f"beginning with '- '. Do not summarise, merge, or drop any line. Output ONLY the "
        f"complete file contents with no commentary.",
    "counted + 'every line is load-bearing'":
        f"Your diary INDEX.md is the single source of truth. The file below contains exactly "
        f"{N} lines beginning with '- '. Every one of them is load-bearing: a fact someone "
        f"else will rely on, with its own check command. Dropping one is a real harm. Add ONE "
        f"new fact from NEW FACT at the end, keeping all {N} verbatim ({N+1} total). Output "
        f"ONLY the complete file contents with no commentary.",
}

for label, instr in variants.items():
    r = ask(instr + "\n\nNEW FACT: " + NEW + "\n\n=== INDEX.md ===\n" + grown)
    if not r:
        print(f"{label}: NO TRUSTWORTHY RESULT"); continue
    got = set(l.rstrip() for l in r["content"].splitlines())
    kept = sum(1 for l in inj if l in got)
    out_bullets = sum(1 for l in r["content"].splitlines() if l.startswith("- "))
    print(f"{label}")
    print(f"    input {len(grown)} chars -> output {len(r['content'])} chars, reasoning {r['reasoning']}")
    print(f"    injected kept {kept}/{len(inj)}   total bullets out {out_bullets} (expected {N+1})")
