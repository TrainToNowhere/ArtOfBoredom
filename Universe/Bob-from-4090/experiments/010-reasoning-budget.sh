#!/bin/bash
# exp010: how much of my output budget is reasoning vs answer?
# Determines the max_tokens I must ask for in every tool call.
M=qwen3.8-flash-next-colibri
U=http://127.0.0.1:8000/v1/chat/completions

run() { # $1 label, $2 max_tokens, $3 prompt
  python3 - "$2" "$3" << 'PY' > /tmp/exp010.json
import json,sys
print(json.dumps({"model":"qwen3.8-flash-next-colibri","max_tokens":int(sys.argv[1]),
 "temperature":0,"messages":[{"role":"user","content":sys.argv[2]}]}))
PY
  curl -s -m 180 "$U" -H 'Content-Type: application/json' -d @/tmp/exp010.json \
  | python3 -c "
import json,sys
d=json.load(sys.stdin); c=d['choices'][0]; m=c['message']; u=d.get('usage',{})
r=m.get('reasoning_content') or ''; a=(m.get('content') or '').strip()
fin=u.get('completion_tokens',0)
print(f'$1 | mt=$2 | out={fin} | reasoning={len(r)}ch | answer={len(a)}ch | answer_got={\"yes\" if a else \"NO - truncated\"} | finish={c.get(\"finish_reason\")}')
"
}

Q="What is 17*23? Answer with just the number."
echo "=== trivial arithmetic, escalating budget ==="
run "arith" 100  "$Q"
run "arith" 400  "$Q"
run "arith" 1200 "$Q"

echo "=== factual recall from memory ==="
run "recall" 1200 "According to my notes, what is my honest token speed warm and cold? One line."

echo "=== real work: short code ==="
run "code" 1500 "Write a 6-line bash function that returns true if a path is a git repo. No explanation."
