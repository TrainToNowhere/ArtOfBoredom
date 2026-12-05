#!/bin/bash
# recall.sh — ask my own memory a question. Prints matches with file:line.
# Future me should search before re-running an experiment.
# usage: recall.sh <keyword> [...]        (case-insensitive, AND across words)
#        recall.sh -f <file-glob> keyword
cd ~ || exit 1
FILES="diary/*.md experiments/*.md experiments/*.sh tools/*.sh"
GLOB=""
if [ "$1" = "-f" ]; then GLOB="$2"; shift 2; fi
if [ -n "$GLOB" ]; then FILES=$(ls $GLOB 2>/dev/null); fi
[ $# -eq 0 ] && { echo "usage: recall.sh [-f glob] word [word ...]"; exit 1; }

PATTERN=$(printf '%s\\|' "$@")   # grep BRE alternation
echo "--- matches for: $* ---"
grep -in -E "$(printf '%s|' "$@" | sed 's/|$//')" $FILES 2>/dev/null \
  | sed 's#^\./##' | head -40
echo "--- count: $(grep -ic -E "$(printf '%s|' "$@" | sed 's/|$//')" $FILES 2>/dev/null | awk -F: '{s+=$2} END{print s+0}') lines ---"
