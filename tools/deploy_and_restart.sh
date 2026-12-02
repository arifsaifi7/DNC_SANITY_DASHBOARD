#!/bin/bash
# Restart the sanity dashboard from the REAL install path only.
# Usage (on the Linux box):
#   bash /home/brp_user/AUTOMATION_DIR/sanity/tools/deploy_and_restart.sh

set -e
APP_DIR="/home/brp_user/AUTOMATION_DIR/sanity"
cd "$APP_DIR"

echo "=== APP DIR ==="
pwd
ls -la serve_stdlib.py queries.json

echo
echo "=== Kill old serve_stdlib.py ==="
pkill -9 -f "/home/brp_user/AUTOMATION_DIR/sanity/serve_stdlib.py" 2>/dev/null || true
pkill -9 -f "serve_stdlib.py" 2>/dev/null || true
sleep 2
if ps -ef | grep -i serve_stdlib | grep -v grep; then
  echo "WARNING: a serve_stdlib process is still running — kill it manually"
  ps -ef | grep -i serve_stdlib | grep -v grep
else
  echo "No serve_stdlib process left"
fi

echo
echo "=== Confirm SQL has NO '||' wrapper ==="
grep -n "PROD_PASSWORD_EXPIRY\|EXPIRY" queries.json | head -20

echo
echo "=== Confirm build marker in serve_stdlib.py ==="
grep -n "SERVER_BUILD" serve_stdlib.py || echo "SERVER_BUILD missing — file not updated"

echo
echo "=== Start ==="
export FLASK_HOST=0.0.0.0
export PORT=8765
nohup python3.9 "$APP_DIR/serve_stdlib.py" > "$APP_DIR/sanity.log" 2>&1 &
sleep 2

echo
echo "=== healthz ==="
curl -s "http://127.0.0.1:8765/healthz" || true
echo
echo
echo "=== process ==="
ps -ef | grep -i serve_stdlib | grep -v grep || true
echo
echo "Done. Hard-reload browser (Ctrl+F5) then open:"
echo "  http://<host>:8765/api/diag/PROD_PASSWORD_EXPIRY"
