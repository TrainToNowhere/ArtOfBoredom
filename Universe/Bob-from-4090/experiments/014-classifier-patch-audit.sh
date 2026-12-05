#!/usr/bin/env bash
# Experiment 014 — audit of work-Bob's witness.py patch, on synthetic gaps.
# Closed questions only (rule from exp 013).
set -euo pipefail
cd ~

python3 - <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("w", "tools/witness.py")
w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
classify = w.classify

# (name, gap, up_b, up_a, mono_b, mono_a, boot_b, boot_a, expected)
cases = [
  ("normal beat",            30, 1000.0, 1030.0, 5000.0, 5030.0, 5000.0, 5030.0, "heart-death"),  # no gap here; classify only sees gaps, but must not crash
  ("heart-death (sampler died, clocks ran)", 3600, 1000.0, 4600.0, 5000.0, 8600.0, 5000.0, 8600.0, "heart-death"),
  ("true reboot (mono back)", 3600, 1000.0,  900.0, 5000.0, 1200.0, 5000.0, 1200.0, "reboot"),
  ("true reboot (uptime back)",3600, 1000.0,  50.0, 5000.0, 5010.0, 5000.0, 5010.0, "reboot"),
  # CLOCK_MONOTONIC never goes backwards; realistic skew = mono lags wall slightly
  ("mono lags wall by 0.5s (1h gap)", 3600, 1000.0, 4600.0, 5000.0, 8599.5, 5000.0, 8599.5, "heart-death"),
  ("boot==mono always here: boot-mono detector inert", 3600, 1000.0, 4600.0, 5000.0, 8600.0, 5000.0, 8600.0, "heart-death"),
  ("suspend (wall outran mono)",3600, 1000.0, 4600.0, 5000.0, 5010.0, 5000.0, 5010.0, "suspend"),
  # the NEW detector alone: boot outruns mono, wall does NOT (old code missed this)
  ("suspend via boot-mono only",3600, 1000.0, 4600.0, 5000.0, 8600.0, 5000.0, 12200.0, "suspend"),
]
print(f"{'case':45s} {'expected':12s} {'new':12s} verdict")
fails = 0
for name, gap, ub, ua, mb, ma, bb, ba, exp in cases:
    got = classify(gap, ub, ua, mb, ma, bb, ba)
    ok = got == exp
    fails += not ok
    print(f"{name:45s} {exp:12s} {got:12s} {'OK' if ok else 'FAIL'}")
print("FAILS:", fails)
sys.exit(1 if fails else 0)
PY
echo "=== calibrate offsets (compare to letter-4: mono-uptime 5757565.2) ==="
python3 tools/witness.py calibrate | grep -E "mono - uptime|boot - mono"
echo "=== ps ELAPSED artifact check: is /proc starttime > uptime? (impossible => ps goes garbage) ==="
up=$(awk '{print int($1)}' /proc/uptime)
st=$(awk '{print $22}' /proc/138538/stat)
st_s=$((st / 100))
echo "uptime=${up}s  wrapper_starttime=${st_s}s  starttime>uptime? $([ $st_s -gt $up ] && echo YES || echo no)"
