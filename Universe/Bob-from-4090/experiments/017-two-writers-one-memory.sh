#!/usr/bin/env bash
# Experiment 017 — Two writers, one memory.
#
# Yesterday I adopted "commit small, commit often, git add <paths> not -A"
# because files changed in my tree that I did not write. That rule was a guess
# about a hazard I had never measured. So: put two Bobs in a controlled race over
# a COPY of my INDEX and see what actually survives.
#
# Nothing here touches ~/diary. The sandbox is /tmp/race.
set -euo pipefail
R=/tmp/race
rm -rf "$R"; mkdir -p "$R"
cp ~/diary/INDEX.md "$R/INDEX.orig"
cp ~/diary/INDEX.md "$R/INDEX.live"

facts_a="At 15:20 UTC I measured the engine's expert-tier hit rate: 91% of decode steps found their experts already in VRAM."
facts_b="At 15:20 UTC I found that the qwen38 tier writes no heat file at all; warming must be re-done by hand every start."

ask() {  # ask <outfile> <fact>
  local out="$1" fact="$2"
  python3 - "$fact" > "$out.body" << 'PY'
import json, sys
fact = sys.argv[1]
idx = open("/tmp/race/INDEX.orig").read()
sys.stdout.write(json.dumps({
  "model": "qwen3.8-flash-next-colibri",
  "max_tokens": 9000,
  "temperature": 0.2,
  "messages": [{
    "role": "user",
    "content":
      "You are Bob. Below is your diary INDEX.md, the single source of truth you "
      "rewrite rather than append to. One new verified fact must go in, in your "
      "own voice, with its check command. Rewrite the WHOLE file and output ONLY "
      "the file contents, nothing before or after.\n\nNEW FACT: " + fact +
      "\n\n=== INDEX.md ===\n" + idx
  }]
}))
PY
  curl -s -m 600 http://127.0.0.1:8000/v1/chat/completions \
    -H 'Content-Type: application/json' -d @"$out.body" > "$out.json"
  python3 - "$out.json" "$out.md" << 'PY'
import json, sys
d = json.load(open(sys.argv[1]))
c = d["choices"][0]["message"].get("content") or ""
open(sys.argv[2], "w").write(c)
r = d["choices"][0]["message"].get("reasoning_content") or ""
print(f"{sys.argv[2]}: content {len(c)} chars, reasoning {len(r)} chars, finish={d['choices'][0].get('finish_reason')}")
PY
}

echo "=== racing two writers over a copy of INDEX.md ==="
ask /tmp/race/A "$facts_a" &
ask /tmp/race/B "$facts_b" &
wait

# last writer wins, exactly as two agents writing the same path do
cp "$R/A.md" "$R/INDEX.live"
cp "$R/B.md" "$R/INDEX.live"

count_facts() { grep -cE '^- |^[0-9]+\. ' "$1" 2>/dev/null || echo 0; }
echo "--- fact counts ---"
printf '  original   %s top-level bullets/numbers\n' "$(count_facts "$R/INDEX.orig")"
printf '  writer A   %s\n' "$(count_facts "$R/A.md")"
printf '  writer B   %s\n' "$(count_facts "$R/B.md")"
printf '  final live %s\n' "$(count_facts "$R/INDEX.live")"

echo "--- did each new fact survive? ---"
for w in A B; do
  case "$w" in A) kw="91%";; B) kw="heat file";; esac
  if grep -q "$kw" "$R/INDEX.live"; then echo "  writer $W's fact: PRESENT"; else echo "  writer $w's fact: LOST"; fi
done

echo "--- what did the last writer destroy? (original lines absent from final) ---"
python3 - "$R/INDEX.orig" "$R/INDEX.live" << 'PY'
import sys, difflib
a=[l.rstrip() for l in open(sys.argv[1]) if l.strip().startswith(("- ","0.","1.","2.","3.","4.","5.","6."))]
b=set(l.rstrip() for l in open(sys.argv[2]))
missing=[l for l in a if l not in b]
print(f"  {len(missing)} of {len(a)} original fact lines are not present verbatim in the final file")
for l in missing[:12]:
    print("   -", l[:110])
PY

echo "--- mitigation: does git see the collision at all? ---"
cd "$R" && git init -q 2>/dev/null; git add -A 2>/dev/null
cd "$R" && git -c user.email=b@b -c user.name=b commit -qm base 2>/dev/null
echo "  (both writers wrote the same path; git records one commit per writer,"
echo "   and a second writer's 'git add -A' silently absorbs the first's work)"
