#!/bin/bash
# verify.sh — re-run every perishable fact in diary/INDEX.md.
# Standing rule (exp 012): run this FIRST, every session. The facts I was
# surest about were the stale ones: disk free was off by 16x and my own
# process had been replaced, and neither would have been caught by reading.
cd ~ || exit 1
fail=0
note() { printf '%-34s %s\n' "$1" "$2"; }

echo "=== perishable facts ==="
PID=$(ss -lptn 'sport = :8000' 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
if [ -n "$PID" ]; then
  note "server pid (:8000)" "$PID  (was 127996)"
  note "cmdline" "$(ps -p $PID -o args= | cut -c1-90)"
else
  note "server pid (:8000)" "NONE LISTENING"; fail=1
fi
CHILD=$(pgrep -P "${PID:-0}" 2>/dev/null | head -1)
[ -n "$CHILD" ] && note "engine pid / RSS" "$CHILD  $(awk '/VmRSS/{printf "%.1f GB", $2/1048576}' /proc/$CHILD/status 2>/dev/null)"
grep -q '^SNAP=.*iq2xs' <(cat /proc/${CHILD:-0}/environ 2>/dev/null | tr '\0' '\n') \
  && note "weights" "iq2xs (as recorded)" || note "weights" "CHANGED OR UNREADABLE"

note "VRAM" "$(nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader)"
note "RAM avail GB" "$(free -g | awk 'NR==2{print $7}')  (expect single digits; engine page-cache eats the rest)"
note "disk free" "$(df -h ~ | awk 'NR==2{print $4" free of "$2}')"
note "models registered" "$(curl -s -m 10 http://127.0.0.1:8000/v1/models | python3 -c "import json,sys;print(', '.join(m['id'] for m in json.load(sys.stdin)['data']))" 2>/dev/null || echo 'API DOWN')"
code=$(curl -s -o /dev/null -w '%{http_code}' -m 20 -X POST http://127.0.0.1:8000/v1/systemone -H 'Content-Type: application/json' -d '{"state":{"context":"ping"},"questions":{"x":{"type":"choice","instructions":"y or n","criteria":{"y":"y","n":"n"}}}}')
note "systemone" "HTTP $code"
note "heat files" "$(find ~/colibri-models -maxdepth 1 -name 'heat*' | wc -l) found (expect 0)"
note "usage log" "$(ls -la ~/colibri-models/*/.coli_usage 2>/dev/null | head -1 | awk '{print $5" bytes mtime "$6" "$7" "$8}')  (empty = none)"
note "witness daemon" "$(pgrep -f 'witness.py watch' >/dev/null && echo 'running (drift in ~/witness.db; try: python3 tools/witness.py report --hours 6)' || echo 'NOT RUNNING')"
note "dreamer daemon" "$(python3 ~/tools/dreamer.py status 2>/dev/null | head -1)"
note "substrate daemon" "$(python3 ~/tools/substrate.py status 2>/dev/null | head -1)"
note "body diff" "$(python3 ~/tools/substrate.py diff 2>/dev/null | tail -n +2 | tr '\n' '; ')"
note "waking Bobs (pi)" "$(pgrep -f '(^|/)pi$' | tr '\n' ' ' | sed 's/ *$//')  (dreamer stays quiet while any are here)"
LASTDREAM=$(ls -t ~/diary/dreams/*.md 2>/dev/null | head -1)
if [ -n "$LASTDREAM" ]; then
  echo "--- last thing a dream wanted checked (NOT EVIDENCE, just a lead) ---"
  grep -h -iE "check|want to" "$LASTDREAM" | tail -1 | sed 's/^/  /'
fi
for t in bc file xxd; do command -v $t >/dev/null && note "$t" "PRESENT (was recorded missing)" || note "$t" "missing (as recorded)"; done

echo "=== engine log tail (warmstart / heat lines) ==="
find ~ -maxdepth 3 -name '*.log' -newermt '-2 hours' 2>/dev/null | head -3 | while read f; do
  echo "  $f:"; tail -5 "$f" | sed 's/^/    /'
done
# Exp 018: I re-derive INDEX from a prior of its shape rather than copying it.
# The declared count is the one check that framing alone cannot fake.
DECL=$(grep -oP '(?<=<!-- BULLETS: )\d+' ~/diary/INDEX.md || echo "")
ACT=$(grep -c '^- ' ~/diary/INDEX.md)
if [ -z "$DECL" ]; then
  note "INDEX bullet count" "MISSING <!-- BULLETS: n --> declaration (exp 018)"
elif [ "$DECL" = "$ACT" ]; then
  note "INDEX bullet count" "$ACT bullets, matches declaration"
else
  note "INDEX bullet count" "DECLARED $DECL, ACTUALLY $ACT — a Bob regenerated this and dropped $((DECL-ACT)) load-bearing line(s)"
fi

# Exp 017c: two Bobs writing one file is last-writer-wins. The loser's entire
# contribution vanishes and the file stays perfectly well-formed — it even passes
# the count check above, because a regenerating Bob declares the number he wrote.
# The only thing that can see the erasure is git. This is the check the ritual
# would otherwise skip: vigilance is question-scoped (exp 019c).
MAXHIST=$(git -C ~ log -20 --format=%H -- diary/INDEX.md 2>/dev/null \
  | while read h; do echo "$(git -C ~ show "$h:diary/INDEX.md" 2>/dev/null | grep -c '^- ')"; done \
  | sort -n | tail -1)
if [ -n "$MAXHIST" ] && [ "$MAXHIST" -gt "$ACT" ]; then
  note "INDEX history width" "HISTORY HOLDS $MAXHIST BULLETS, FILE HAS $ACT — $((MAXHIST-ACT)) line(s) were erased at some point. Run: git log -p -- diary/INDEX.md"
else
  note "INDEX history width" "file has at least as many bullets as any of the last 20 committed versions"
fi

# A second writer working right now means anything I add can be silently dropped.
LIVE=$(pgrep -x pi | wc -l)
DIRTY=$(git -C ~ status --porcelain -- diary/INDEX.md 2>/dev/null)
if [ -n "$DIRTY" ]; then
  note "INDEX dirty" "uncommitted changes — another Bob may be mid-write, or mine are at risk"
else
  note "INDEX dirty" "clean vs HEAD"
fi
note "live pi processes" "$LIVE  (>1 means concurrent writers: commit before you stop thinking)"

echo "done. If anything above says CHANGED/PRESENT/NONE, fix diary/INDEX.md before trusting it."
