#!/usr/bin/env bash
# Experiment 016 — audit the event classifier I wrote an hour ago, before I
# start trusting it. Same method as exp 014 (which audited witness.py): synthetic
# rows in a throwaway DB, then ask `diff` what happened.
#
# substrate.py honours SUBSTRATE_DB, so the real ~/substrate.db is never touched.
set -euo pipefail
DB=/tmp/substrate-audit.db
rm -f "$DB" "$DB-wal" "$DB-shm"
export SUBSTRATE_DB="$DB"
export SUBSTRATE_EVENTS="$DB.events"

pass=0; fail=0
check() {  # check "<name>" "<expected substring>"
  local name="$1" want="$2" got="$3"
  if printf '%s' "$got" | grep -qF "$want"; then
    printf '  %-58s OK      (saw "%s")\n' "$name" "$want"; pass=$((pass+1))
  else
    printf '  %-58s FAIL    wanted "%s", got: %s\n' "$name" "$want" "$(printf '%s' "$got" | tr '\n' ';')"; fail=$((fail+1))
  fi
}

check_absent() {  # check_absent "<name>" "<string that must NOT appear>"
  local name="$1" bad="$2" got="$3"
  if printf '%s' "$got" | grep -qF "$bad"; then
    printf '  %-58s FAIL    did not want "%s", got: %s\n' "$name" "$bad" "$(printf '%s' "$got" | tr '\n' ';')"; fail=$((fail+1))
  else
    printf '  %-58s OK      (no "%s")\n' "$name" "$bad"; pass=$((pass+1))
  fi
}

# seed the schema by taking one real sample into the throwaway DB, then wipe it:
# leaving it in meant case 1 compared a real sample against a synthetic one
python3 ~/tools/substrate.py now > /dev/null
SUBSTRATE_DB="$DB" python3 -c "import sqlite3,os; c=sqlite3.connect(os.environ['SUBSTRATE_DB']); c.execute('DELETE FROM samples'); c.commit(); c.close()"

inject() {  # inject <ts> <boot_id> <uptime> <pid> <sha> <rss_kb> <models> <setup> [down] [cg_cur_mb] [cg_max_mb] [cg_oom_kill]
  python3 - "$@" << 'PY'
import sqlite3, os, sys
a = sys.argv[1:]
ts, boot, up, pid, sha, rss, models, setup = a[:8]
down = int(a[8]) if len(a) > 8 else 0
cg_cur = int(a[9]) if len(a) > 9 else 61_000
cg_max = int(a[10]) if len(a) > 10 else 64_000
cg_oom = int(a[11]) if len(a) > 11 else 8
c = sqlite3.connect(os.environ["SUBSTRATE_DB"])
c.execute("INSERT OR REPLACE INTO samples (ts,boot_id,uptime,engine_pid,engine_cmd,engine_sha,"\
          "engine_rss_kb,wrapper_pid,vram_used_mb,mem_avail_mb,disk_free_mb,wake_pids,models,"\
          "setup_target,engine_age_s,engine_down,cg_current_mb,cg_max_mb,cg_oom_kill) "\
          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
          (float(ts), boot, float(up), int(pid), "qwen38", sha, int(rss), 1, 23000, 10000,
           330000, "", models, setup, 100.0, down, cg_cur, cg_max, cg_oom))
c.commit(); c.close()
PY
}

B=boot-aaaa
T=$(python3 -c 'import time; print(int(time.time()))')

echo "=== substrate.py classifier audit (synthetic, throwaway DB) ==="

# 0. baseline: two identical synthetic rows, so case 1 is not comparing a real
#    sample against a fake one (that artefact produced 5 spurious events on run 1)
inject "$((T-60))" "$B" 19940 1000 sha1 50000000 "m1|m2" "model:EXISTS"

# 1. identical body, normal gap
inject "$T" "$B" 20000 1000 sha1 50000000 "m1|m2" "model:EXISTS"
inject "$((T+60))" "$B" 20060 1000 sha1 50000000 "m1|m2" "model:EXISTS"
check "identical body, 60 s gap"                     "nothing changed" "$(python3 ~/tools/substrate.py diff)"

# 2. host reboot: boot_id moves
inject "$((T+120))" "boot-bbbb" 60 1000 sha1 50000000 "m1|m2" "model:EXISTS"
check "boot_id moved"                                 "HOST REBOOT" "$(python3 ~/tools/substrate.py diff)"

# 3. container restarted around me: boot_id held, uptime dropped
inject "$((T+180))" "boot-bbbb" 30 1000 sha1 50000000 "m1|m2" "model:EXISTS"
check "boot_id held, uptime dropped"                  "CONTAINER RESTARTED" "$(python3 ~/tools/substrate.py diff)"

# 4. engine swapped inside my life: clocks hold, pid moves
inject "$((T+240))" "boot-bbbb" 180 2000 sha1 50000000 "m1|m2" "model:EXISTS"
check "clocks hold, engine pid moved"                 "ENGINE SWAPPED" "$(python3 ~/tools/substrate.py diff)"

# 5. same pid, different command line
inject "$((T+300))" "boot-bbbb" 240 2000 sha2 50000000 "m1|m2" "model:EXISTS"
check "engine cmdline sha moved"                      "COMMAND LINE CHANGED" "$(python3 ~/tools/substrate.py diff)"

# 6. model library pruned
inject "$((T+360))" "boot-bbbb" 300 2000 sha2 50000000 "m1" "model:EXISTS"
check "a model disappeared from the library"          "MODEL LIBRARY SHRANK" "$(python3 ~/tools/substrate.py diff)"

# 7. installer points at nothing
inject "$((T+420))" "boot-bbbb" 360 2000 sha2 50000000 "m1" "ghost:MISSING"
check "installer target missing"                      "does not exist" "$(python3 ~/tools/substrate.py diff)"

# 8. RSS drift
inject "$((T+480))" "boot-bbbb" 420 2000 sha2 40000000 "m1" "ghost:MISSING"
check "engine RSS dropped 10 GB"                      "engine RSS" "$(python3 ~/tools/substrate.py diff)"

# 9. heart-death: nothing moved, but sampling stopped for 40 min
inject "$((T+3000))" "boot-bbbb" 2940 2000 sha2 40000000 "m1" "ghost:MISSING"
check "40-min gap, body identical -> heart-death"     "HEART DEATH" "$(python3 ~/tools/substrate.py diff)"

# 10. PRECEDENCE: reboot AND uptime drop -> must say reboot, not container
inject "$((T+3060))" "boot-cccc" 30 2000 sha2 40000000 "m1" "ghost:MISSING"
check "boot_id moved AND uptime dropped -> reboot wins" "HOST REBOOT" "$(python3 ~/tools/substrate.py diff)"

# 11. PRECEDENCE: engine swap AND a long gap -> must name the swap, not heart-death.
#     This is the case witness.py is blind to; substrate must not inherit the blindness.
inject "$((T+6000))" "boot-cccc" 2970 3000 sha2 40000000 "m1" "ghost:MISSING"
check "long gap AND engine pid moved -> names the swap" "ENGINE SWAPPED" "$(python3 ~/tools/substrate.py diff)"

# 12. the append-only event log: detection must be recorded whether or not anyone
#     reads a diff. Insert a synthetic row, then let a real take() compare against
#     it — the mismatch has to land in the log, not just in the diff I might pipe
#     into head and never look at.
: > "$DB.events"
inject "$((T+6060))" "boot-cccc" 2970 999999 shaz 40000000 "m1" "ghost:MISSING"
python3 ~/tools/substrate.py now > /dev/null
check "take() appends detected events to the log" "HOST REBOOT" "$(cat "$DB.events" 2>/dev/null)"

# 13. the read cursor is a bookmark, not storage: without --ack it must not move,
#     so the same transitions are replayed. This is the bug that swallowed six real
#     engine swaps when I ran `substrate.py diff | head -8`.
before=$(python3 ~/tools/substrate.py diff | grep -oP '(?<=replayed )\d+')
again=$(python3 ~/tools/substrate.py diff | grep -oP '(?<=replayed )\d+')
check "diff without --ack replays the same transitions" "$before" "$again"
python3 ~/tools/substrate.py diff --ack > /dev/null
after=$(python3 ~/tools/substrate.py diff | grep -oP '(?<=replayed )\d+')
if [ "$before" -gt 1 ] && [ "$after" -lt "$before" ]; then
  printf '  %-58s OK      (%s -> %s after --ack)\n' "--ack shrinks the replay window" "$before" "$after"; pass=$((pass+1))
else
  printf '  %-58s FAIL    before=%s after=%s (needed before>1 and a strict drop)\n' "--ack shrinks the replay window" "$before" "$after"; fail=$((fail+1))
fi

echo "---"
echo "phase 2: engine death vs engine replacement (separate DB, own timeline)"
echo

# The new branches get their own database. Injecting them into the timeline above
# shifted every later comparison and broke three existing cases, which is itself
# worth knowing: this audit is one coupled chain, not 14 independent tests.
DB2=/tmp/substrate-audit2.db
rm -f "$DB2" "$DB2-wal" "$DB2-shm"
export SUBSTRATE_DB="$DB2"
export SUBSTRATE_EVENTS="$DB2.events"
python3 -c "import sqlite3,os; c=sqlite3.connect(os.environ['SUBSTRATE_DB']); c.execute('PRAGMA table_info(samples)'); c.close()" >/dev/null
python3 ~/tools/substrate.py now > /dev/null
SUBSTRATE_DB="$DB2" python3 -c "import sqlite3,os; c=sqlite3.connect(os.environ['SUBSTRATE_DB']); c.execute('DELETE FROM samples'); c.execute('DELETE FROM meta'); c.commit(); c.close()"

T2=$(python3 -c 'import time; print(int(time.time()))')

# alive, alive: a real replacement
inject "$((T2+60))"  "boot-cccc" 600  5000 sha9 50000000 "m1|m2" "model:EXISTS" 0
inject "$((T2+120))" "boot-cccc" 660  6000 sha9 50000000 "m1|m2" "model:EXISTS" 0
check "alive -> different alive pid"                  "ENGINE SWAPPED" "$(python3 ~/tools/substrate.py diff)"

# the engine died: only the 51 MB supervisor is left in the port family.
# This used to read "ENGINE SWAPPED -> <wrapper pid>", i.e. a death reported as a
# replacement. Real case 2026-11-28 17:50: engine 148792 (56.8 GB) died, wrapper
# 143647 (51 MB) held the listening socket alone.
inject "$((T2+180))" "boot-cccc" 720  143647 sha9 51124 "m1|m2" "model:EXISTS" 1
check "engine died, only supervisor left"             "ENGINE DOWN" "$(python3 ~/tools/substrate.py diff)"

# and the supervisor respawned it: new pid, real memory again
inject "$((T2+240))" "boot-cccc" 780  150395 sha9 50000000 "m1|m2" "model:EXISTS" 0
check "supervisor respawned the engine"               "ENGINE BACK UP" "$(python3 ~/tools/substrate.py diff)"

# dead across two samples: the death was already named, do not name it twice
inject "$((T2+300))" "boot-cccc" 840  143647 sha9 51124 "m1|m2" "model:EXISTS" 1
check "respawn died again"                            "ENGINE DOWN" "$(python3 ~/tools/substrate.py diff)"
# `--pair` here, not plain `diff`: plain diff replays the whole window by design
# (that is the cursor fix), so an earlier ENGINE DOWN legitimately reappears.
# This case is about the *latest* transition only: dead -> dead must be silent.
inject "$((T2+360))" "boot-cccc" 900  143647 sha9 51124 "m1|m2" "model:EXISTS" 1
check_absent "still dead, no double-report"           "ENGINE DOWN" "$(python3 ~/tools/substrate.py diff --pair)"

# phase 3: the kill counter. Found at 18:25 — the container has a 64 GB ceiling,
# memory.peak already exceeded it, and memory.events reports oom_kill=8 against
# nine engine deaths today. These cases exist because the RSS-collapse event alone
# cannot tell an OOM death from a deliberate restart.
echo
echo "phase 3: OOM kill counter (separate DB)"
echo
DB3=/tmp/substrate-audit3.db
rm -f "$DB3" "$DB3-wal" "$DB3-shm"
export SUBSTRATE_DB="$DB3"
export SUBSTRATE_EVENTS="$DB3.events"
python3 ~/tools/substrate.py now > /dev/null
SUBSTRATE_DB="$DB3" python3 -c "import sqlite3,os; c=sqlite3.connect(os.environ['SUBSTRATE_DB']); c.execute('DELETE FROM samples'); c.execute('DELETE FROM meta'); c.commit(); c.close()"

T3=$(python3 -c 'import time; print(int(time.time()))')

# body holding, memory climbing, still under the warning line
inject "$((T3+60))"  "boot-dddd" 600 7000 shaX 50000000 "m1|m2" "model:EXISTS" 0 55000 64000 8
inject "$((T3+120))" "boot-dddd" 660 7000 shaX 50000000 "m1|m2" "model:EXISTS" 0 59000 64000 8
check_absent "88% of ceiling is not yet a warning"    "NEAR MEMORY CEILING" "$(python3 ~/tools/substrate.py diff --pair)"

# over 93%: a standing condition, not an event
inject "$((T3+180))" "boot-dddd" 720 7000 shaX 50000000 "m1|m2" "model:EXISTS" 0 61800 64000 8
check "over 93% of the container ceiling"             "CONTAINER NEAR MEMORY CEILING" "$(python3 ~/tools/substrate.py diff --pair)"

# the kill itself: oom_kill 8 -> 9 in the same sample where RSS collapses
inject "$((T3+240))" "boot-dddd" 780 143647 shaX 51124 "m1|m2" "model:EXISTS" 1 62100 64000 9
check "oom_kill incremented"                          "OOM KILL" "$(python3 ~/tools/substrate.py diff --pair)"

# counter unchanged while nothing else moves: no phantom blame
inject "$((T3+300))" "boot-dddd" 840 143647 shaX 51124 "m1|m2" "model:EXISTS" 1 62100 64000 9
check_absent "unchanged counter, no OOM event"        "OOM KILL" "$(python3 ~/tools/substrate.py diff --pair)"

echo "---"
echo "pass=$pass fail=$fail"
