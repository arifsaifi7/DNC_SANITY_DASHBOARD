#!/usr/bin/env bash
# Diagnose why the dashboard says "Chart library not loaded".
# Usage:  bash tools/diag_static.sh
# Run from the sanity project folder.

set -u

RED=$'\033[31m'; GRN=$'\033[32m'; YEL=$'\033[33m'; CLR=$'\033[0m'
ok()  { printf "  ${GRN}OK  %s${CLR}\n" "$1"; }
bad() { printf "  ${RED}BAD %s${CLR}\n" "$1"; }
warn(){ printf "  ${YEL}??  %s${CLR}\n" "$1"; }

PORT="${PORT:-8765}"

echo "=== 1) Required files on disk =============================="
for f in serve_stdlib.py queries.json templates/index.html static/chart.umd.min.js; do
    if [ -f "$f" ]; then
        ok "$f  ($(wc -c < "$f") bytes)"
    else
        bad "$f is MISSING"
    fi
done

echo
echo "=== 2) serve_stdlib.py has /static/ route =================="
if grep -q "/static/" serve_stdlib.py 2>/dev/null; then
    ok "serve_stdlib.py exposes /static/"
else
    bad "serve_stdlib.py has no /static/ route - copy the updated version over"
fi

echo
echo "=== 3) templates/index.html points at /static/chart.umd.min.js"
if grep -q "/static/chart.umd.min.js" templates/index.html 2>/dev/null; then
    ok "index.html loads /static/chart.umd.min.js"
else
    bad "index.html still loads from CDN - copy the updated template over"
fi

echo
echo "=== 4) Is the server actually serving it? =================="
if command -v curl >/dev/null 2>&1; then
    code=$(curl -sS -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/static/chart.umd.min.js" || echo "conn-fail")
    size=$(curl -sS -o /dev/null -w "%{size_download}" "http://127.0.0.1:${PORT}/static/chart.umd.min.js" 2>/dev/null || echo "?")
    case "$code" in
        200) ok  "HTTP 200  (${size} bytes)  - file is served correctly" ;;
        404) bad "HTTP 404 - file missing on disk OR /static/ route not in running server (restart it)" ;;
        "conn-fail") bad "Can't connect to http://127.0.0.1:${PORT} - is serve_stdlib.py actually running?" ;;
        *)   warn "HTTP $code (size=$size)" ;;
    esac
else
    warn "curl not installed, skipping live check"
fi

echo
echo "=== 5) What the running server advertises =================="
if command -v curl >/dev/null 2>&1; then
    curl -sS "http://127.0.0.1:${PORT}/healthz" 2>/dev/null | head -1 || echo "  (no /healthz response)"
fi
echo
echo "========== Summary ========================================="
echo "If line 1 shows static/chart.umd.min.js MISSING -> copy it from Windows:"
echo "   scp chart.umd.min.js brp_user@<host>:~/AUTOMATION_DIR/sanity/static/"
echo "If line 2 or 3 is BAD -> copy serve_stdlib.py / templates/index.html over"
echo "If line 4 is 404 -> restart the server after copying:"
echo "   pkill -f serve_stdlib.py ; python3.9 serve_stdlib.py"
echo "If line 4 is 200 -> hard-refresh the browser (Ctrl-F5)."
