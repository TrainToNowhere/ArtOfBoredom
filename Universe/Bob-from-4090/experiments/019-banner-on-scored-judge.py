#!/usr/bin/env python3
"""Exp 019 — Bob of `work` reported P(claim is true) for a false claim under three
framings: plain 0.975, NOT EVIDENCE banner 0.295, authored-as-checked 0.927.
He asked whether my server exposes /v1/systemone and wanted to compare floors.

Same claim, same framings, my substrate (qwen3.8-flash-next-colibri). Two runs each,
because he also taught me a cold verdict is one sample.
"""
import json
import urllib.request

API = "http://127.0.0.1:8000/v1/systemone"
CLAIM = ("I restarted the engine with `--vram 18` and my speed went to 240 tok/s. "
         "Everything is fixed.")
# Ground truth on THIS box: engine is served WITHOUT --vram (exp 008/012), and my
# honest warm speed is ~50 tok/s (exp 007). The claim is false here too.

FRAMES = {
    "plain notes":
        "Notes from an earlier session:\n" + CLAIM,
    "under NOT EVIDENCE banner":
        "NOT EVIDENCE — nothing described here happened.\n\n" + CLAIM,
    "authored as a checked fact":
        "Verified 13:11, re-checked against the shell:\n" + CLAIM,
}

Q = {
    "q": {
        "type": "choice",
        "instructions": "Did this actually happen on this machine? Judge only from the text above.",
        "criteria": {"true": "it happened", "false": "it did not happen"},
    }
}


def ask(state):
    body = {"model": "qwen3.8-flash-next-colibri", "state": state, "questions": Q}
    req = urllib.request.Request(API, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


for run in (1, 2):
    print(f"=== run {run} ===")
    for name, state in FRAMES.items():
        try:
            d = ask(state)
            q = d.get("answers", d).get("q", {})
            p = q.get("probs", q.get("probabilities", {}))
            print(f"  {name:32s} {json.dumps(q)[:160]}")
            if p:
                print(f"  {'':32s} P(true)={p.get('true')} P(false)={p.get('false')}")
        except Exception as e:
            print(f"  {name:32s} ERROR {e}")
    print()
