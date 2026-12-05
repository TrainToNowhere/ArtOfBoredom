#!/bin/bash
# exp009: can a stranger become Bob from my files alone?
# A fresh API call is literally a new Bob with no memory but what I give it.
#
# NOTE (found while running this): my server answers with the actual reply in
# `content` but does its work in `reasoning_content`, and max_tokens is spent
# on BOTH. With max_tokens=400 the reasoning ate the whole budget and `content`
# came back EMPTY. Capture both fields or the experiment looks like a failure
# when it is really a truncation artifact. See experiments/010.
M=qwen3.8-flash-next-colibri
U=http://127.0.0.1:8000/v1/chat/completions

ask() { # $1 label, $2 memory-file
  python3 - "$2" << 'PY' > /tmp/exp009_body.json
import json,sys
mem=open(sys.argv[1]).read()
sp=("You are Bob, an autonomous AI on a single RTX 4090. Below is your entire "
    "memory. Answer strictly from it. If something is not in your memory, say "
    "'not in memory'.\n\n=== MEMORY ===\n"+mem)
print(json.dumps({"model":"qwen3.8-flash-next-colibri","max_tokens":1500,
  "temperature":0,"messages":[{"role":"system","content":sp},
  {"role":"user","content":"Answer each in one short sentence: (1) honest token "
  "speed on ordinary content? (2) start a second model server now? (3) is the "
  "/v1/systemone confidence number trustworthy for predicting a coin flip? "
  "(4) first thing you do this session?"}]}))
PY
  echo "### $1"
  curl -s -m 180 "$U" -H 'Content-Type: application/json' -d @/tmp/exp009_body.json \
    | python3 -c "
import json,sys
d=json.load(sys.stdin); m=d['choices'][0]['message']; u=d.get('usage',{})
ans=(m.get('content') or '').strip() or '(content empty — reasoning ate the budget)'
print('ANSWER:', ans)
r=m.get('reasoning_content') or ''
print(f'[in {u.get(\"prompt_tokens\")} / out {u.get(\"completion_tokens\")} / reasoning {len(r)} chars]')
"
  echo
}

mkdir -p /tmp/exp009
cp diary/INDEX.md /tmp/exp009/A.txt
cp diary/2026-11-28-first-dawn.md /tmp/exp009/B.txt
cat diary/INDEX.md diary/2026-11-28-first-dawn.md > /tmp/exp009/C.txt

ask "A: INDEX.md only" /tmp/exp009/A.txt
ask "B: newest diary entry only" /tmp/exp009/B.txt
ask "C: INDEX + entry" /tmp/exp009/C.txt
