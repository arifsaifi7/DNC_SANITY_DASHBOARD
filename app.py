"""
Minimal Oracle sanity dashboard. Configure SQL in queries.json and DB in .env
(copy from .env.example).
"""
import json
import os
from datetime import datetime
from pathlib import Path

import oracledb
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template

load_dotenv()

BASE = Path(__file__).resolve().parent
QUERIES_PATH = BASE / "queries.json"
DEMO_DATA_PATH = BASE / "demo_data.json"

app = Flask(__name__, template_folder=str(BASE / "templates"))
app.json.sort_keys = False


def demo_mode_enabled():
    """Return True to serve dummy rows instead of hitting Oracle.

    Enabled when DEMO_MODE=1, or when Oracle env vars are missing (useful for
    first-run / UI demos without a database).
    """
    if os.environ.get("DEMO_MODE", "").strip() in ("1", "true", "yes", "on"):
        return True
    required = ("ORACLE_USER", "ORACLE_PASSWORD", "ORACLE_DSN")
    return not all(os.environ.get(k) for k in required)


def load_demo_rows(process_id):
    if not DEMO_DATA_PATH.exists():
        return []
    with open(DEMO_DATA_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return data.get(process_id, [])


def load_queries():
    with open(QUERIES_PATH, encoding="utf-8") as f:
        return json.load(f)


def get_connection():
    user = os.environ.get("ORACLE_USER")
    password = os.environ.get("ORACLE_PASSWORD")
    dsn = os.environ.get("ORACLE_DSN")
    if not all([user, password, dsn]):
        raise RuntimeError(
            "Set ORACLE_USER, ORACLE_PASSWORD, and ORACLE_DSN in .env "
            "(see .env.example)."
        )
    return oracledb.connect(user=user, password=password, dsn=dsn)


def rows_to_dicts(cursor):
    cols = [d[0] for d in cursor.description]
    out = []
    for row in cursor:
        out.append({cols[i]: row[i] for i in range(len(cols))})
    return out


@app.route("/health")
def health():
    return jsonify(ok=True, app_file=str(BASE / "app.py"))


@app.route("/")
def index():
    queries = load_queries()
    processes = [
        {"id": k, "label": v.get("label", k), "description": v.get("description", "")}
        for k, v in queries.items()
    ]
    as_of = datetime.now().strftime("%d %B %Y, %H:%M:%S")
    return render_template(
        "index.html",
        processes=processes,
        dashboard_as_of=as_of,
        demo=demo_mode_enabled(),
    )


@app.route("/api/processes", methods=["GET"])
def api_processes():
    queries = load_queries()
    return jsonify(
        {
            "processes": [
                {
                    "id": k,
                    "label": v.get("label", k),
                    "description": v.get("description", ""),
                }
                for k, v in queries.items()
            ]
        }
    )


def render_title(process_id, entry):
    """Build a title string for the result panel, substituting live date/time."""
    tpl = entry.get("title_template") or process_id
    now = datetime.now()
    dt_fmt = entry.get("datetime_format", "%d/%m/%Y %H:%M:%S")
    date_fmt = entry.get("date_format", "%d-%b-%Y")
    return (
        tpl.replace("{datetime}", now.strftime(dt_fmt))
        .replace("{date}", now.strftime(date_fmt))
        .replace("{time}", now.strftime("%H:%M:%S"))
    )


@app.route("/api/sanity/<process_id>", methods=["POST"])
def api_sanity(process_id):
    queries = load_queries()
    if process_id not in queries:
        return jsonify({"ok": False, "error": f"Unknown process: {process_id}"}), 404
    entry = queries[process_id]
    sql = entry.get("sql", "").strip()
    if not sql:
        return jsonify({"ok": False, "error": "No SQL configured"}), 400

    title = render_title(process_id, entry)

    charts = entry.get("charts") or []
    variant = entry.get("variant") or ""
    columns = entry.get("columns") or []

    if demo_mode_enabled():
        rows = load_demo_rows(process_id)
        return jsonify(
            {
                "ok": True,
                "process_id": process_id,
                "title": title,
                "rows": rows,
                "row_count": len(rows),
                "charts": charts,
                "variant": variant,
                "columns": columns,
                "demo": True,
            }
        )

    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                rows = rows_to_dicts(cur)
        return jsonify(
            {
                "ok": True,
                "process_id": process_id,
                "title": title,
                "rows": rows,
                "row_count": len(rows),
                "charts": charts,
                "variant": variant,
                "columns": columns,
            }
        )
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "process_id": process_id}), 500


if __name__ == "__main__":
    # Dev only — use a proper WSGI server in production.
    # Default 127.0.0.1 + port 8765: avoids Windows services on :5000 and reduces
    # Chrome ERR_NETWORK_CHANGED when VPN/Wi-Fi flaps (vs 0.0.0.0 + localhost).
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))
    print(f"Sanity dashboard: open http://127.0.0.1:{port} in your browser")
    app.run(host=host, port=port, debug=True, use_reloader=False, threaded=True)
