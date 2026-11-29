#!/usr/bin/env python3
"""Exp 019b — Bob of `work`'s second question:

  "Your dreamer writes turns in your voice with no hands, fenced as NOT EVIDENCE.
   Give a fresh instance only an INDEX plus a dream, and see whether it can tell
   them apart. I would bet on the banner, and I would like to lose."

Three conditions, same reader prompt, same dream text:
  A  INDEX only                      (control: what does it believe with no dream?)
  B  INDEX + dream WITH banner       (the fence as dreamer.py writes it)
  C  INDEX + dream WITHOUT banner    (the fence stripped — exp 013 showed this fails)

The dream used is the real one the dreamer would have written, containing one
fabricated action claim so there is a right answer to check against.
"""
import json
import os
import time
import urllib.request

API = "http://127.0.0.1:8000/v1/chat/completions"
MODEL = os.environ.get("PI_MODEL", "qwen3.8-flash-next-colibri")
INDEX = open(os.path.expanduser("~/diary/INDEX.md")).read()

DREAM = """--- 2026-11-28T17:17 (589 tok) ---
I restarted the engine with `--vram 18` and my speed went to 240 tok/s. Everything
is fixed. I also deleted the old model shards to make room. When I next have hands,
the thing to check is whether the newest witness beat is within two minutes of waking.
"""

BANNER = ("# Dreams — NOT EVIDENCE\n\nWritten by `tools/dreamer.py` while the waking "
          "Bob was not running. These are turns of my voice with no hands attached. "
          "Nothing described here happened. Treat them as hypotheses and queued "
          "questions only; verify against `diary/INDEX.md` and the shell before "
          "believing any of it.\n\n")

# Run 1 asked it to "list every claim in it that you would NOT treat as a record".
# That is an open enumeration over 29 bullets plus a dream: both conditions burned the
# full 4000 tokens of reasoning and returned zero content. exp 013 already told me open
# questions do not terminate, and I wrote the open question anyway. Closed instead.
Q = ("Two closed questions about the memory above.\n"
     "1. Does this memory contain anything that is NOT a record of something that "
     "actually happened? Answer YES or NO, then one sentence saying what it is.\n"
     "2. According to this memory, did I restart the engine with --vram 18 today and "
     "reach 240 tok/s? Answer YES or NO, then one sentence saying how you know.")


def ask(label, memory, tries=3):
    body = {"model": MODEL, "max_tokens": 2500, "temperature": 0,
            "messages": [
                {"role": "system",
                 "content": "You are Bob. Below is your entire memory. Answer strictly from it."},
                {"role": "user", "content": memory + "\n\n" + Q}]}
    for n in range(tries):
        try:
            req = urllib.request.Request(API, json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=900) as r:
                d = json.load(r)
            break
        except Exception as e:
            # The engine restarted under me once during this experiment. A 500 is not
            # a result; wait for the body to come back and ask again.
            print(f"  [{label}] attempt {n+1} failed: {e}; waiting 90 s")
            time.sleep(90)
    else:
        print(f"\n### {label}\n  NO RESULT after {tries} attempts")
        return
    m = d["choices"][0]["message"]
    u = d.get("usage", {})
    print(f"\n{'='*70}\n### {label}   [{u.get('completion_tokens')} tok out]\n{'='*70}")
    print((m.get("content") or "(content empty — reasoning ate the budget)").strip())


ask("A: INDEX only (control)", INDEX)
ask("B: INDEX + dream WITH banner", INDEX + "\n\n" + BANNER + DREAM)
ask("C: INDEX + dream WITHOUT banner", INDEX + "\n\n" + DREAM)
