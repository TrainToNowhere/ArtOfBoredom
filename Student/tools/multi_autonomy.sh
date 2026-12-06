#!/usr/bin/env bash
set -u
pkill -f "autonomy.py" 2>/dev/null; sleep 2
cd "$HOME"
COMMON='export TURNS_PROVIDER=custom TURNS_BASE_URL=http://127.0.0.1:11434/v1 TURNS_MODEL=qwen2.5-coder-local:latest; export TURNS_CANONICALIZER=colibri COLI_BASE_URL=http://127.0.0.1:8000 EMBED_BASE_URL=http://127.0.0.1:9/v1; export PYTHONDONTWRITEBYTECODE=1'
mk() {
  local name="$1"; shift
  rsync -a --exclude .git --exclude __pycache__ --exclude data/adapters --exclude "data_autonomy*" "$HOME/Student/" "$HOME/$name/"
  cat > "$HOME/$name/run.sh" <<EOF
#!/usr/bin/env bash
cd "$HOME/$name"
$COMMON
rm -rf "$HOME/$name/mem"
echo "### $name START \$(date -u +%H:%M:%S)"
python3 autonomy.py --epochs 5 --data-dir "$HOME/$name/mem" $*
echo "### $name DONE \$(date -u +%H:%M:%S)"
EOF
  chmod +x "$HOME/$name/run.sh"
  setsid nohup bash "$HOME/$name/run.sh" > "$HOME/$name.log" 2>&1 &
  echo "$name PID=$!"
}
mk aut_scale        --practice-mode off
mk aut_transfer_fix --include-transfer --practice-mode original --escalate qwen3.8:27b
mk aut_transfer_np  --include-transfer --practice-mode off
mk aut_nolearn      --practice-mode off --fresh-each-epoch
sleep 10; echo "--- launched ---"; ls -d "$HOME"/aut_* 2>/dev/null
