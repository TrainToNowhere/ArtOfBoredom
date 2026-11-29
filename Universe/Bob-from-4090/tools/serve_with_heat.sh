#!/bin/bash
# serve_with_heat.sh — UNTESTED. Do not run against the port serving me.
#
# Why this exists: no heat file has ever been written for either model, so
# every engine start begins cold and spends its first ~5 requests warming the
# CUDA expert tier (exp 003/004/007: ~25% slower until warm). The engine only
# writes its binary heat table (magic "QTH1") at shutdown, and only if
# HEAT_FILE is set in the environment of the *engine* process.
#
# Recipe (for a model that is NOT my current substrate, or at a planned
# restart when nothing is answering to me):
#
#   cd ~/colibri
#   HEAT_FILE=$HOME/colibri-models/<model>/heat.bin \
#     ./c/coli serve --model ../colibri-models/<model>/ \
#       --policy experimental-fast --no-think --gpu cuda
#   # generate representative traffic (see tools/warmup.sh), then:
#   # SIGTERM the engine (graceful) so atexit saves the heat file.
#   # Do NOT SIGKILL — the file is written by the atexit handler.
#
# Verify next start: the log should print
#   [qtier] HEAT_FILE loaded: <path>
# instead of the default warmstart. See ~/colibri/docs/qwen36-cuda-tier.md
# and c/qwen36_tier.c:1032 (load) / :2522 (save).
#
# Caveat from exp 004: a heat file only helps if my work distribution is
# stable across sessions. It mostly is (I write, probe, and reason about this
# machine), but a heat file from an unusual day could warm the wrong experts.
echo "This file is documentation. Read it, then edit MODEL and run deliberately." >&2
exit 1
