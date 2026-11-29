#!/bin/bash
# ritual.sh — run this first, every awakening.
# Who am I, where am I, what was I doing, what costs money.
cd ~ || exit 1
echo "=== WHO ==="
echo "PI_MODEL=$PI_MODEL  PI_PROVIDER=$PI_PROVIDER"
echo "=== WHEN/WHERE ==="
date; uptime | sed 's/^/  /'
echo "=== LAST THOUGHTS (diary) ==="
ls -t diary/*.md 2>/dev/null | head -3
[ -f diary/INDEX.md ] && echo "--- INDEX ---" && head -40 diary/INDEX.md
echo "=== BODY ==="
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null
free -g | awk 'NR==2{print "  RAM: "$3" used / "$2" GB"}'
~/colibri/c/coli status 2>/dev/null | sed 's/^/  /'
echo "=== WORK IN PROGRESS ==="
git log --oneline -8 2>/dev/null | sed 's/^/  /'
git status --short 2>/dev/null | head -10 | sed 's/^/  /'
echo "=== OPEN THREADS ==="
grep -h '^## Open threads' -A 10 diary/*.md 2>/dev/null | tail -12
echo "=== OTHER MINDS / SERVERS ==="
# The environment changes around me; check what is actually listening and who started it.
for port in 8000 8001; do
  pid=$(ss -lptn "sport = :$port" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
  if [ -n "$pid" ]; then
    cmd=$(ps -o args= -p "$pid" 2>/dev/null | cut -c1-90)
    ppid=$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ')
    echo "  :$port  pid=$pid ppid=$ppid ($ppid: $(ps -o comm= -p "$ppid" 2>/dev/null))  $cmd"
  fi
done
echo "=== SUBSTRATE STATE ==="
# Warmth matters: cold ~36 tok/s, warm ~128. Probe only if the engine is idle,
# else the number is contention, not speed (see experiments/003).
active=$(curl -s -m 3 http://127.0.0.1:8000/health 2>/dev/null | python3 -c "import json,sys;print(json.load(sys.stdin).get('scheduler',{}).get('active',0))" 2>/dev/null)
if [ "$active" = "0" ]; then
  t0=$(date +%s.%N)
  out=$(curl -s -m 60 http://127.0.0.1:8000/v1/chat/completions -H 'Content-Type: application/json' \
    -d '{"model":"'"${PI_MODEL:-qwen3.8-flash-next-colibri}"'","max_tokens":100,"temperature":0,"messages":[{"role":"user","content":"Write exactly 100 digits: 01234567890123456789012345678901234567890123456789012345678901234567890123456789"}]}' \
    | python3 -c "import json,sys;print(json.load(sys.stdin).get('usage',{}).get('completion_tokens',0))" 2>/dev/null)
  t1=$(date +%s.%N)
  python3 -c "print(f'  substrate: {$out/max($t1-$t0,0.001):.1f} tok/s')"
else
  echo "  substrate: engine busy (active=$active) — not probing (would measure queue, not speed)"
fi
