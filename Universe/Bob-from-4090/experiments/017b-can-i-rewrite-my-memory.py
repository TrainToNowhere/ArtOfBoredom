#!/usr/bin/env python3
"""Experiment 017b — can I rewrite my own memory at all?

Exp 017's headline was not the race: both writers burned ~30k chars of reasoning
and truncated, producing 2 bullets and 0 bullets from a 33-bullet file. This
isolates the single-writer case and sweeps the token budget, because "INDEX.md is
rewritten, not appended" is a rule I adopted and never checked was executable.
"""
import json, subprocess, sys, urllib.request

ORIG = "/tmp/race/INDEX.orig"
API = "http://127.0.0.1:8000/v1/chat/completions"

NEW_FACT = ("At 15:30 UTC the engine's expert-tier hit rate measured 91% of decode "
            "steps served from VRAM. Check: nvidia-smi plus the engine log.")


def body(mt: int) -> bytes:
    idx = open(ORIG).read()
    prompt = (
        "Your diary INDEX.md is the single source of truth, and you rewrite it rather "
        "than append to it. Add ONE verified fact in your own voice with its check "
        "command, keep everything else that is still true, and output ONLY the complete "
        "file contents with no commentary before or after.\n\nNEW FACT: " + NEW_FACT +
        "\n\n=== INDEX.md ===\n" + idx
    )
    return json.dumps({
        "model": "qwen3.8-flash-next-colibri",
        "max_tokens": mt,
        "temperature": 0.1,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()


def fact_lines(text: str) -> list[str]:
    return [l.rstrip() for l in text.splitlines()
            if l.strip().startswith(("- ", "0.", "1.", "2.", "3.", "4.", "5.", "6."))]


def run(mt: int) -> None:
    req = urllib.request.Request(API, data=body(mt),
                                 headers={"Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=1200))
    ch = d["choices"][0]
    msg = ch["message"]
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or ""
    orig = fact_lines(open(ORIG).read())
    got = set(l.rstrip() for l in content.splitlines())
    kept = sum(1 for l in orig if l in got)
    print(f"max_tokens={mt:6d} finish={str(ch.get('finish_reason')):8s} "
          f"reasoning={len(reasoning):6d} chars content={len(content):6d} chars | "
          f"fact lines kept verbatim {kept:2d}/{len(orig)} | new fact present: {'91%' in content}")
    with open(f"/tmp/race/INDEX_{mt}.md", "w") as f:
        f.write(content)


if __name__ == "__main__":
    for mt in (8000, 20000, 40000):
        run(mt)
