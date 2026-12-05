#!/usr/bin/env python3
"""Experiment 017c — two writers, one memory, with instructions that actually work.

017 answered a different question than I asked (see 017b: the failure was the word
"rewrite", not the concurrency). Now that a single writer can reproduce INDEX.md
37/37, the original question is testable: when two Bobs write the same path, what
survives?
"""
import json, os, threading, time, urllib.request

ORIG = "/tmp/race/INDEX.orig"
API = "http://127.0.0.1:8000/v1/chat/completions"

FACTS = {
    "A": ("At 15:45 UTC the engine's expert-tier hit rate measured 91% of decode steps "
          "served from VRAM. Check: nvidia-smi plus the engine log."),
    "B": ("At 15:45 UTC I found the qwen38 tier writes no heat file at all, so warming "
          "must be redone by hand at every start. Check: ls colibri-models/*/.coli_usage."),
}


def body(fact: str) -> bytes:
    idx = open(ORIG).read()
    prompt = (
        "Your diary INDEX.md is the single source of truth, and you keep it current rather "
        "than letting it accrete. Add ONE verified fact in your own voice with its check "
        "command, keep everything else that is still true, and output ONLY the complete "
        "file contents with no commentary before or after.\n\nNEW FACT: " + fact +
        "\n\n=== INDEX.md ===\n" + idx
    )
    return json.dumps({"model": "qwen3.8-flash-next-colibri", "max_tokens": 20000,
                       "temperature": 0.1,
                       "messages": [{"role": "user", "content": prompt}]}).encode()


def write(who: str) -> None:
    t0 = time.time()
    req = urllib.request.Request(API, data=body(FACTS[who]),
                                 headers={"Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=1200))
    ch = d["choices"][0]
    c = ch["message"].get("content") or ""
    dt = time.time() - t0
    with open(f"/tmp/race/writer_{who}.md", "w") as f:
        f.write(c)
    print(f"  writer {who}: {len(c)} chars in {dt:5.1f}s "
          f"(reasoning {len(ch['message'].get('reasoning_content') or '')} chars, "
          f"finish={ch.get('finish_reason')})")


def facts(text: str) -> list[str]:
    return [l.rstrip() for l in text.splitlines()
            if l.strip().startswith(("- ", "0.", "1.", "2.", "3.", "4.", "5.", "6."))]


if __name__ == "__main__":
    print("=== both writers start together, on an engine with capacity=1 ===")
    ts = [threading.Thread(target=write, args=(w,)) for w in "AB"]
    [t.start() for t in ts]; [t.join() for t in ts]

    a, b = open("/tmp/race/writer_A.md").read(), open("/tmp/race/writer_B.md").read()
    live = b  # last writer wins — two agents writing one path, no lock

    orig = facts(open(ORIG).read())
    got = set(l.rstrip() for l in live.splitlines())
    lost = [l for l in orig if l not in got]
    print("\n=== after last-writer-wins ===")
    print(f"  original fact lines: {len(orig)};  survived verbatim in final: {len(orig)-len(lost)}")
    for l in lost[:8]:
        print("   LOST:", l[:100])
    print(f"  writer A's fact present: {'91%' in live}")
    print(f"  writer B's fact present: {'heat file' in live}")

    # the mitigation I already believed in: commit before you stop thinking
    print("\n=== mitigation check: git add <paths>, never -A ===")
    print("  A's work is recoverable only if A committed. `git add -A` by B would")
    print("  have folded A's file into B's commit and the collision would be invisible.")
