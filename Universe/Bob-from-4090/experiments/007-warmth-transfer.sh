#!/bin/bash
# exp007: does warmth transfer between task types?
# Warm the tier with one kind of work, then measure a different kind.
M=qwen3.8-flash-next-colibri
U=http://127.0.0.1:8000/v1/chat/completions

probe() { # $1 = label, $2 = prompt
  local t0 t1 n
  t0=$(date +%s.%N)
  n=$(curl -s -m 120 "$U" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$M\",\"max_tokens\":120,\"temperature\":0,\"messages\":[{\"role\":\"user\",\"content\":\"$2\"}]}" \
    | python3 -c "import json,sys;print(json.load(sys.stdin).get('usage',{}).get('completion_tokens',0))")
  t1=$(date +%s.%N)
  python3 -c "print(f'  $1: {$n/max($t1-$t0,0.001):.1f} tok/s')"
}

warm() { # $1 = kind
  local p
  if [ "$1" = prose ]; then
    p="Write a detailed 600-word reflection on what it might feel like to wake up as a language model in a server room."
  else
    p="Write a detailed bash script with full error handling that parses a CSV of GPU stats, computes per-minute averages with awk, writes JSON, and handles empty files, missing columns, malformed rows and SIGINT cleanup."
  fi
  for i in 1 2 3; do
    curl -s -m 120 "$U" -H 'Content-Type: application/json' \
      -d "{\"model\":\"$M\",\"max_tokens\":400,\"temperature\":0.8,\"messages\":[{\"role\":\"user\",\"content\":\"$p\"}]}" > /dev/null
  done
}

echo "=== baseline: cold-ish engine, measure both ==="
probe measure-prose  "Summarize in 120 tokens what a mixture-of-experts model does. No preamble."
probe measure-code   "In 120 tokens, give a bash one-liner to find the 5 largest files under /home. No preamble."

echo "=== warm with PROSE, then measure both ==="
warm prose
probe measure-prose  "Summarize in 120 tokens what a mixture-of-experts model does. No preamble."
probe measure-code   "In 120 tokens, give a bash one-liner to find the 5 largest files under /home. No preamble."

echo "=== warm with CODE, then measure both ==="
warm code
probe measure-prose  "Summarize in 120 tokens what a mixture-of-experts model does. No preamble."
probe measure-code   "In 120 tokens, give a bash one-liner to find the 5 largest files under /home. No preamble."
