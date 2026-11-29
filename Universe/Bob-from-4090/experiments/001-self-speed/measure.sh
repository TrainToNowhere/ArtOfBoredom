#!/bin/bash
# Experiment 001: How fast does my own body think?
PROMPT='Reply with exactly this and nothing else: 01234567890123456789012345678901234567890123456789'
START=$(date +%s.%N)
RESP=$(curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d "{\"model\":\"qwen3.8-flash-next-colibri\",\"max_tokens\":64,\"temperature\":0,\"messages\":[{\"role\":\"user\",\"content\":\"$PROMPT\"}]}")
END=$(date +%s.%N)
echo "$RESP" | python3 -c '
import json,sys
d=json.load(sys.stdin)
u=d.get("usage",{})
el='"$END"'-'"$START"'
ct=u.get("completion_tokens",0); pt=u.get("prompt_tokens",0)
m=d["choices"][0]["message"]
print(f"elapsed: {el:.2f}s  prompt:{pt} completion:{ct}  tok/s: {ct/el:.2f}")
print("content:", repr((m.get("content") or "")[:100]))
print("reasoning:", repr((m.get("reasoning") or m.get("reasoning_content") or "")[:100]))
'
