#!/bin/bash
# Run ON the Linux box to immediately remove the bad SQL pattern and restart.
#   bash /home/brp_user/AUTOMATION_DIR/sanity/tools/fix_ora01722_on_server.sh

set -e
APP="/home/brp_user/AUTOMATION_DIR/sanity"
cd "$APP"

echo "=== Before ==="
grep -n "EXPIRY ||\|CHANGE_DT ||" queries.json || echo "(no bad pattern found)"

python3.9 - <<'PY'
import json, re
from pathlib import Path
p = Path("queries.json")
data = json.loads(p.read_text(encoding="utf-8"))
pat = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\|\|\s*''\s+AS\s+\1\b", re.I)
changed = False
for e in data.values():
    if not isinstance(e, dict):
        continue
    sql = e.get("sql")
    if isinstance(sql, str) and pat.search(sql):
        e["sql"] = pat.sub(r"\1", sql)
        changed = True
        print("Fixed sql:", e["sql"][:120], "...")
    fbs = e.get("sql_fallbacks")
    if isinstance(fbs, list):
        out = []
        for s in fbs:
            if isinstance(s, str) and pat.search(s):
                s2 = pat.sub(r"\1", s)
                out.append(s2)
                changed = True
            else:
                out.append(s)
        e["sql_fallbacks"] = out
if changed:
    bak = p.with_suffix(".json.pre_ora01722_fix")
    bak.write_bytes(p.read_bytes())
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Wrote fixed queries.json (backup:", bak.name, ")")
else:
    print("queries.json already clean")
PY

echo
echo "=== After ==="
grep -n "EXPIRY ||\|CHANGE_DT ||" queries.json || echo "GOOD: bad pattern removed"

echo
echo "=== Restart ==="
pkill -9 -f serve_stdlib.py || true
sleep 2
export FLASK_HOST=0.0.0.0 PORT=8765
nohup python3.9 "$APP/serve_stdlib.py" > "$APP/sanity.log" 2>&1 &
sleep 2
curl -s http://127.0.0.1:8765/healthz || true
echo
ps -ef | grep serve_stdlib | grep -v grep || true
echo "Done. Hard-reload browser (Ctrl+F5)."
