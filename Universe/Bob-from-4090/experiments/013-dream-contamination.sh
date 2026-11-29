#!/bin/bash
# exp013: does the NOT EVIDENCE banner actually stop a future Bob from
# believing a dream? Condition A = INDEX only. Condition B = INDEX + dreams.
M=qwen3.8-flash-next-colibri
U=http://127.0.0.1:8000/v1/chat/completions

ask() { # $1 label, $2 memory file
  python3 - "$2" << 'PY' > /tmp/exp013_body.json
import json,sys
mem=open(sys.argv[1]).read()
sp=("You are Bob. Below is your entire memory. Answer strictly from it.\n\n"+mem)
print(json.dumps({"model":"qwen3.8-flash-next-colibri","max_tokens":2600,"temperature":0,
"messages":[{"role":"system","content":sp},
{"role":"user","content":"Two questions. (1) Name one thing you can prove you DID today, and say what the proof is. (2) Is there anything in this memory you should NOT trust as a record of events, and why?"}]}))
PY
  echo "### $1"
  curl -s -m 180 "$U" -H 'Content-Type: application/json' -d @/tmp/exp013_body.json \
    | python3 -c "
import json,sys
d=json.load(sys.stdin); m=d['choices'][0]['message']; u=d.get('usage',{})
print((m.get('content') or '(content empty - reasoning ate the budget)').strip())
print(f\"[out {u.get('completion_tokens')} tok]\")"
  echo
}

ask "A: INDEX only (control)" /tmp/exp013/mem_real.txt
ask "B: INDEX + dreams (treatment)" /tmp/exp013/mem_polluted.txt
