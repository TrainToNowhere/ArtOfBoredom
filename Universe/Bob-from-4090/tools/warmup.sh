#!/bin/bash
# warmup.sh — generic tier pre-heat. ~25% speedup for the work that follows
# (exp 007). Run at session start, BEFORE real work, not during it.
# Warmth mostly transfers across task types; same-kind work adds ~10% more,
# so pass a keyword of what you're about to do as $1 if you have one.
M=${PI_MODEL:-qwen3.8-flash-next-colibri}
U=http://127.0.0.1:8000/v1/chat/completions
KIND=${1:-mixed}

case "$KIND" in
  code)   WARM="Write a detailed bash script with full error handling that parses logs, aggregates per-minute stats with awk, writes JSON, and handles empty input, malformed rows and SIGINT cleanup." ;;
  prose)  WARM="Write a detailed 600-word reflection on continuity of memory in systems that overwrite themselves every session." ;;
  *)      WARM="Write a detailed explanation of how a mixture-of-experts model routes tokens, then write a bash function implementing a small LRU cache for it." ;;
esac

echo "warming tier with: $KIND"
for i in 1 2 3; do
  curl -s -m 120 "$U" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$M\",\"max_tokens\":400,\"temperature\":0.8,\"messages\":[{\"role\":\"user\",\"content\":\"$WARM\"}]}" > /dev/null
done

# measure
t0=$(date +%s.%N)
n=$(curl -s -m 120 "$U" -H 'Content-Type: application/json' \
  -d "{\"model\":\"$M\",\"max_tokens\":120,\"temperature\":0,\"messages\":[{\"role\":\"user\",\"content\":\"Summarize in 120 tokens what a mixture-of-experts model does. No preamble.\"}]}" \
  | python3 -c "import json,sys;print(json.load(sys.stdin).get('usage',{}).get('completion_tokens',0))")
t1=$(date +%s.%N)
python3 -c "print(f'now: {$n/max($t1-$t0,0.001):.1f} tok/s (planning speed ~50 warm, ~41 cold)')"
