#!/usr/bin/env bash
set -u
pkill -f "[a]utonomy.py" 2>/dev/null; pkill -f "[s]elfcure.py" 2>/dev/null; sleep 2
cd "$HOME"
mk() {
  local name="$1"; shift
  rsync -a --exclude .git --exclude __pycache__ --exclude data/adapters "$HOME/Student/" "$HOME/$name/"
  cat > "$HOME/$name/run.sh" <<EOF
#!/usr/bin/env bash
cd "$HOME/$name"
export TURNS_PROVIDER=custom TURNS_BASE_URL=http://127.0.0.1:11434/v1 TURNS_MODEL=qwen2.5-coder-local:latest
export TURNS_CANONICALIZER=colibri COLI_BASE_URL=http://127.0.0.1:8000 EMBED_BASE_URL=http://127.0.0.1:9/v1 PYTHONDONTWRITEBYTECODE=1
rm -rf "$HOME/$name/mem"
echo "### $name START \$(date -u +%H:%M:%S)"
python3 selfcure.py --data-dir "$HOME/$name/mem" --teacher qwen3.8:27b --epochs 6 $*
echo "### $name DONE \$(date -u +%H:%M:%S)"
EOF
  chmod +x "$HOME/$name/run.sh"; setsid nohup bash "$HOME/$name/run.sh" > "$HOME/$name.log" 2>&1 & echo "$name PID=$!"
}
mk sc_aggressive  --min-failures 1 --window 2 --practice on
mk sc_conservative --min-failures 2 --window 3 --practice on
mk sc_control     --practice off
sleep 12; echo launched
