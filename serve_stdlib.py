"""
Standalone DNC Process Sanity Dashboard — stdlib only (plus optional oracledb).

Usage:
    python serve_stdlib.py
    # then open http://127.0.0.1:8765

Oracle credentials are read from a plain key=value file
(default: /home/brp_user/oracle_password.txt) containing:

    username=...
    password=...
    host=...
    port=...
    service=...

Override the path with env var ORACLE_CRED_FILE.
Force demo mode any time with env var DEMO_MODE=1.
If oracledb is missing or the creds file can't be read, the server
falls back to DEMO mode automatically (reads demo_data.json).
"""

import json
import os
import re
import sys
import html
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Tuple
from urllib.parse import unquote

BASE = Path(__file__).resolve().parent
QUERIES_PATH = BASE / "queries.json"
DEMO_DATA_PATH = BASE / "demo_data.json"
TEMPLATE_PATH = BASE / "templates" / "index.html"
STATIC_DIR = BASE / "static"
ENV_PATH = BASE / ".env"
DEFAULT_CRED_FILE = "/home/brp_user/oracle_password.txt"

STATIC_MIME = {
    ".js":   "application/javascript; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".map":  "application/json; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png":  "image/png",
    ".jpg":  "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif":  "image/gif",
    ".svg":  "image/svg+xml",
    ".ico":  "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".txt":  "text/plain; charset=utf-8",
}


# ------------------------------------------------------------------ helpers

def load_dotenv(path: Path) -> None:
    """Very small .env parser: KEY=VALUE lines, `#` comments, optional quotes."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        os.environ.setdefault(k, v)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


# Matches the broken pattern that caused ORA-01722 on PASSWORD_EXPIRY:
#   EXPIRY || '' AS EXPIRY   /   CHANGE_DT || '' AS CHANGE_DT
_BAD_CONCAT_AS_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\|\|\s*''\s+AS\s+\1\b",
    re.IGNORECASE,
)


def sanitize_sql(sql: str) -> str:
    """Strip `COL || '' AS COL` wrappers that trigger ORA-01722 on some views."""
    if not sql:
        return sql
    return _BAD_CONCAT_AS_RE.sub(r"\1", sql)


def sanitize_queries_inplace(queries: dict) -> bool:
    """Fix bad SQL in-memory (and on disk). Returns True if anything changed."""
    changed = False
    for _pid, entry in queries.items():
        if not isinstance(entry, dict):
            continue
        sql = entry.get("sql")
        if isinstance(sql, str) and _BAD_CONCAT_AS_RE.search(sql):
            entry["sql"] = sanitize_sql(sql)
            changed = True
        fbs = entry.get("sql_fallbacks")
        if isinstance(fbs, list):
            new_fbs = []
            for item in fbs:
                if isinstance(item, str) and _BAD_CONCAT_AS_RE.search(item):
                    new_fbs.append(sanitize_sql(item))
                    changed = True
                else:
                    new_fbs.append(item)
            entry["sql_fallbacks"] = new_fbs
    return changed


def read_queries() -> dict:
    """Load queries.json and auto-repair the known ORA-01722 SQL pattern."""
    queries = read_json(QUERIES_PATH)
    if sanitize_queries_inplace(queries):
        try:
            write_queries_atomic(queries)
            print(
                "[queries] Auto-fixed EXPIRY||'' / CHANGE_DT||'' SQL pattern "
                "in queries.json (was causing ORA-01722)."
            )
        except Exception as e:  # noqa: BLE001
            print(f"[queries] Auto-fix skipped (could not write): {e}")
    return queries


# Oracle driver — prefer cx_Oracle (already on the target host),
# fall back to the newer oracledb if cx_Oracle isn't available.
ORA_DRIVER_NAME = None
try:
    import cx_Oracle as ora  # type: ignore
    ORA_DRIVER_NAME = "cx_Oracle"
    ORACLE_AVAILABLE = True
except Exception:
    try:
        import oracledb as ora  # type: ignore
        ORA_DRIVER_NAME = "oracledb"
        ORACLE_AVAILABLE = True
    except Exception:
        ora = None
        ORACLE_AVAILABLE = False


def get_oracle_config() -> dict:
    """Read key=value credentials file (your existing pattern)."""
    path = os.environ.get("ORACLE_CRED_FILE", DEFAULT_CRED_FILE)
    credentials: dict = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            credentials[key.strip()] = value.strip()
    return credentials


def demo_mode_enabled() -> bool:
    """Demo mode is ONLY active when DEMO_MODE=1 is explicitly set.
    Otherwise we always run the live SQL from queries.json, and surface
    any Oracle/connection error to the UI instead of hiding it behind
    demo data."""
    return os.environ.get("DEMO_MODE", "").strip() in ("1", "true", "yes")


def render_title(process_id: str, entry: dict) -> str:
    """Expand placeholders in title_template.

    Supported placeholders:
        {datetime}  -> now, formatted with datetime_format
        {date}      -> today, formatted with date_format
        {yesterday} -> today minus 1 day, same format as {date}
                       (use this when the report is SYSDATE-1 data)
        {time}      -> current wall-clock H:M:S
    """
    from datetime import timedelta

    tpl = entry.get("title_template") or process_id
    now = datetime.now()
    yesterday = now - timedelta(days=1)
    dt_fmt = entry.get("datetime_format", "%d/%m/%Y %H:%M:%S")
    date_fmt = entry.get("date_format", "%d-%b-%Y")
    return (
        tpl.replace("{datetime}", now.strftime(dt_fmt))
        .replace("{date}", now.strftime(date_fmt))
        .replace("{yesterday}", yesterday.strftime(date_fmt))
        .replace("{time}", now.strftime("%H:%M:%S"))
    )


def connect_to_oracle():
    """Open an Oracle connection using the key=value creds file.

    Mirrors your existing pattern:
        conn_str = user/pass@//host:port/service
        conn = ora.connect(conn_str)
    """
    if not ORACLE_AVAILABLE:
        raise RuntimeError(
            "No Oracle driver available on this host "
            "(neither cx_Oracle nor oracledb is importable)"
        )
    cfg = get_oracle_config()
    connection_str = (
        f"{cfg['username']}/{cfg['password']}"
        f"@//{cfg['host']}:{cfg['port']}/{cfg['service']}"
    )
    return ora.connect(connection_str)


def _row_to_jsonable(row, cols):
    """Convert Oracle row values to JSON-safe Python types."""
    from datetime import date, datetime as _dt

    out = {}
    for name, val in zip(cols, row):
        if isinstance(val, (_dt, date)):
            val = val.isoformat(sep=" ")
        elif hasattr(val, "read"):  # LOB
            try:
                val = val.read()
            except Exception:
                val = str(val)
        out[name] = val
    return out


def _run_query(conn, sql: str):
    """Execute `sql` on an already-open connection and return JSON-safe rows."""
    cur = conn.cursor()
    try:
        cur.execute(sql)
        cols = [d[0] for d in cur.description]
        return [_row_to_jsonable(row, cols) for row in cur.fetchall()]
    finally:
        cur.close()


def _run_query_with_fallbacks(conn, sql: str, fallbacks=None):
    """Try primary SQL, then each fallback, return (rows, sql_used).

    Used when a view raises ORA-01722 (bad TO_NUMBER inside the view) so we
    can transparently switch to a base table / safer SELECT.

    Also auto-strips the known-bad `COL || '' AS COL` pattern before trying,
    and prefers the cleaned SQL first when the stored SQL still has it.
    """
    tried = []
    raw_primary = (sql or "").strip()
    clean_primary = sanitize_sql(raw_primary).strip()
    candidates = []
    # Prefer cleaned SQL first when the stored one still has the bad pattern.
    if clean_primary and clean_primary != raw_primary:
        candidates.append(clean_primary)
    if raw_primary:
        candidates.append(raw_primary)
    for fb in list(fallbacks or []):
        fb_clean = sanitize_sql((fb or "").strip()).strip()
        if fb_clean and fb_clean not in candidates:
            candidates.append(fb_clean)
    last_err = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            rows = _run_query(conn, candidate)
            return rows, candidate
        except Exception as e:  # noqa: BLE001
            last_err = e
            tried.append(f"{e.__class__.__name__}: {e}  << SQL: {candidate}")
            continue
    detail = "\n".join(f"  - {t}" for t in tried) or "(no SQL tried)"
    raise RuntimeError(
        f"{last_err}\n\nAll candidate SQLs failed:\n{detail}"
    )


def query_oracle(sql: str):
    """Convenience wrapper: open connection, run one query, close."""
    conn = connect_to_oracle()
    try:
        return _run_query(conn, sql)
    finally:
        conn.close()


# Build number — bump whenever we ship a fix so /healthz proves the Linux
# box is actually running the new serve_stdlib.py (not a stale process).
SERVER_BUILD = "2026-12-02-ora01722-sql-autosanitize-v4"


# --------------------------------------------------------------- templating

PROCESS_BLOCK_RE = re.compile(
    r"\{% for p in processes %\}(.*?)\{% endfor %\}",
    re.DOTALL,
)


def render_template(processes, dashboard_as_of: str) -> str:
    src = TEMPLATE_PATH.read_text(encoding="utf-8")

    def expand_processes(match: "re.Match") -> str:
        inner = match.group(1)
        out = []
        for p in processes:
            block = (
                inner.replace("{{ p.id }}", html.escape(p["id"]))
                .replace("{{ p.description }}", html.escape(p["description"]))
                .replace("{{ p.label }}", html.escape(p["label"]))
            )
            out.append(block)
        return "".join(out)

    src = PROCESS_BLOCK_RE.sub(expand_processes, src)
    src = src.replace("{{ dashboard_as_of }}", html.escape(dashboard_as_of))
    return src


def build_processes(queries: dict):
    return [
        {"id": pid, "label": entry.get("label", pid), "description": entry.get("description", "")}
        for pid, entry in queries.items()
    ]


# Valid process IDs only allow A-Z, 0-9 and underscore.
PROCESS_ID_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
ALLOWED_VARIANTS = {
    "",
    # Built-in process-specific variants
    "alert", "sms", "treat", "bip", "bip-ir", "ths",
    # Fancy themes
    "airtel", "jio", "vi", "ocean", "sunset", "forest",
    "gold", "midnight", "royal",
}
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{3,8}$")
ALLOWED_THRESHOLD_OPS = {
    "==", "!=", "<", "<=", ">", ">=",
    "like", "not like",
}
THRESHOLD_OP_ALIASES = {
    "eq": "==", "ne": "!=",
    "lt": "<", "le": "<=", "gt": ">", "ge": ">=",
    # LIKE family
    "LIKE": "like", "Like": "like",
    "nlike": "not like", "notlike": "not like",
    "NOT LIKE": "not like", "Not Like": "not like",
}


def normalise_thresholds(raw):
    """Validate the optional thresholds list from the Add/Modify form.

    Accepts a list of rules, each a dict like:
        {"column": "RECON_COUNT", "op": ">", "value": 10,
         "color": "#f8a5a5", "fg": "#7f1d1d"}

    Returns the cleaned list (possibly empty). Raises ValueError on bad input.
    """
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise ValueError("thresholds must be a list of rules")
    out = []
    for i, r in enumerate(raw, start=1):
        if not isinstance(r, dict):
            raise ValueError(f"Threshold rule #{i} must be an object")
        col = str(r.get("column", "")).strip()
        if not col:
            raise ValueError(f"Threshold rule #{i}: column is required")
        op = str(r.get("op", "")).strip()
        op = THRESHOLD_OP_ALIASES.get(op, op)
        if op not in ALLOWED_THRESHOLD_OPS:
            raise ValueError(
                f"Threshold rule #{i}: op must be one of "
                f"{', '.join(sorted(ALLOWED_THRESHOLD_OPS))}"
            )
        raw_value = r.get("value", "")
        if op in ("like", "not like"):
            # LIKE patterns are always strings — never coerce to a number,
            # otherwise "%100%" would round-trip through float() weirdly.
            value = str(raw_value)
            if not value:
                raise ValueError(f"Threshold rule #{i}: value is required")
        else:
            try:
                value = float(raw_value)
                if value == int(value):
                    value = int(value)
            except (TypeError, ValueError):
                value = str(raw_value).strip()
            if isinstance(value, str) and not value:
                raise ValueError(f"Threshold rule #{i}: value is required")
        color = str(r.get("color", "")).strip()
        if not HEX_COLOR_RE.match(color):
            raise ValueError(
                f"Threshold rule #{i}: color must be a hex code like #f8a5a5"
            )
        fg = str(r.get("fg", "")).strip()
        if fg and not HEX_COLOR_RE.match(fg):
            raise ValueError(
                f"Threshold rule #{i}: fg must be a hex code or empty"
            )
        rule = {"column": col, "op": op, "value": value, "color": color}
        if fg:
            rule["fg"] = fg
        out.append(rule)
    return out


def write_queries_atomic(data: dict) -> None:
    """Write queries.json atomically and keep a single .bak rolling backup."""
    tmp = QUERIES_PATH.with_suffix(".json.tmp")
    bak = QUERIES_PATH.with_suffix(".json.bak")
    tmp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if QUERIES_PATH.exists():
        try:
            bak.write_bytes(QUERIES_PATH.read_bytes())
        except Exception:
            pass
    os.replace(tmp, QUERIES_PATH)


def normalise_new_process(raw: dict) -> Tuple[str, dict]:
    """Validate the JSON payload from the front-end Add-Process form.

    Returns (process_id, entry_dict). Raises ValueError with a user-friendly
    message on any problem.
    """
    pid = str(raw.get("process_id", "")).strip().upper()
    if not PROCESS_ID_RE.match(pid):
        raise ValueError(
            "Process ID must start with a letter and contain only "
            "A–Z, 0–9 and underscore (e.g. MY_NEW_PROCESS)."
        )
    label = str(raw.get("label", "")).strip()
    if not label:
        raise ValueError("Label is required.")
    sql = str(raw.get("sql", "")).strip()
    if not sql:
        raise ValueError("SQL is required.")
    if sql.rstrip().endswith(";"):
        sql = sql.rstrip().rstrip(";").rstrip()
    variant = str(raw.get("variant", "")).strip().lower()
    if variant not in ALLOWED_VARIANTS:
        raise ValueError(
            f"Variant must be one of: {', '.join(sorted(ALLOWED_VARIANTS - {''}))} or blank."
        )
    description = str(raw.get("description", "")).strip()
    title_template = str(raw.get("title_template", "")).strip()
    thresholds = normalise_thresholds(raw.get("thresholds"))

    entry: dict = {
        "label": label,
        "description": description or f"{label} sanity check",
        "sql": sql,
    }
    if title_template:
        entry["title_template"] = title_template
        entry.setdefault("datetime_format", "%d-%b-%Y %H:%M:%S")
    if variant:
        entry["variant"] = variant
    if thresholds:
        entry["thresholds"] = thresholds
    return pid, entry


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "SanityDashboard/1.0"

    # Silence the default noisy access log; keep just one compact line.
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # ----- GET -----
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path == "/healthz":
            self._json(200, {
                "ok": True,
                "demo": demo_mode_enabled(),
                "build": SERVER_BUILD,
            })
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return
        # Return the raw queries.json entry for one process (used by the
        # Add/Modify modal to pre-fill the form).
        m = re.match(r"^/api/processes/([A-Za-z0-9_\-]+)/?$", path)
        if m:
            pid = unquote(m.group(1)).upper()
            try:
                queries = read_queries()
                if pid not in queries:
                    self._json(404, {"ok": False, "error": f"Unknown process: {pid}"})
                    return
                self._json(200, {"ok": True, "process_id": pid, "entry": queries[pid]})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._json(500, {"ok": False, "error": str(e)})
            return
        # Browser-friendly SQL diagnostic: tries primary + fallbacks and
        # reports which ones succeed. Open in the browser as:
        #   http://host:8765/api/diag/PROD_PASSWORD_EXPIRY
        m = re.match(r"^/api/diag/([A-Za-z0-9_\-]+)/?$", path)
        if m:
            self._handle_diag(unquote(m.group(1)).upper())
            return
        self._json(404, {"ok": False, "error": "Not found"})

    # ----- POST -----
    def do_POST(self):
        # Add a new process to queries.json.
        if self.path.rstrip("/") == "/api/processes":
            self._handle_add_process_route()
            return
        # Run a sanity check (existing behaviour).
        m = re.match(r"^/api/sanity/([A-Za-z0-9_\-]+)/?$", self.path)
        if not m:
            self._json(404, {"ok": False, "error": "Not found"})
            return
        process_id = unquote(m.group(1))
        try:
            payload = self._handle_sanity(process_id)
            self._json(200, payload)
        except KeyError:
            self._json(404, {"ok": False, "error": f"Unknown process: {process_id}"})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            msg = str(e)
            # ORA-01722 usually means a column/expression is being treated as a
            # number (e.g. TO_NUMBER on a date string, or DATE arithmetic on
            # VARCHAR2). Surface a short hint so the UI is actionable.
            if "ORA-01722" in msg or "invalid number" in msg.lower():
                msg = (
                    msg
                    + "\n\nHint: Do NOT use EXPIRY||'' wrappers. Restart after "
                    + "copying the latest serve_stdlib.py + queries.json to "
                    + "/home/brp_user/AUTOMATION_DIR/sanity then open "
                    + f"/api/diag/{process_id} to see working SQL candidates."
                )
            self._json(500, {
                "ok": False,
                "error": msg,
                "process_id": process_id,
                "build": SERVER_BUILD,
            })

    # ----- PUT -----
    def do_PUT(self):
        m = re.match(r"^/api/processes/([A-Za-z0-9_\-]+)/?$", self.path)
        if not m:
            self._json(404, {"ok": False, "error": "Not found"})
            return
        pid = unquote(m.group(1)).upper()
        try:
            body = self._read_json_body()
            # Force the body's process_id to match the URL so the form fields
            # go through the same normalisation/validation pipeline.
            body["process_id"] = pid
            _, new_entry = normalise_new_process(body)
            queries = read_queries()
            if pid not in queries:
                self._json(404, {"ok": False, "error": f"Unknown process: {pid}"})
                return
            # Preserve advanced fields the modal doesn't expose (columns,
            # charts, datasets, etc.) — only overwrite the editable ones.
            old = queries[pid]
            EDITABLE = {"label", "description", "sql", "title_template",
                        "datetime_format", "variant", "thresholds"}
            merged = dict(old)
            for k, v in new_entry.items():
                merged[k] = v
            # Drop optional fields the user cleared from the form.
            for k in ("title_template", "variant", "thresholds"):
                if k in EDITABLE and k not in new_entry and k in merged:
                    del merged[k]
            queries[pid] = merged
            write_queries_atomic(queries)
            self._json(200, {
                "ok": True,
                "process_id": pid,
                "process": {
                    "id": pid,
                    "label": merged.get("label", pid),
                    "description": merged.get("description", ""),
                },
                "updated": True,
            })
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": str(e)})

    # ----- DELETE -----
    def do_DELETE(self):
        m = re.match(r"^/api/processes/([A-Za-z0-9_\-]+)/?$", self.path)
        if not m:
            self._json(404, {"ok": False, "error": "Not found"})
            return
        pid = unquote(m.group(1)).upper()
        try:
            queries = read_queries()
            if pid not in queries:
                self._json(404, {"ok": False, "error": f"Unknown process: {pid}"})
                return
            del queries[pid]
            write_queries_atomic(queries)
            self._json(200, {"ok": True, "process_id": pid, "deleted": True})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": str(e)})

    # ----- POST helpers -----
    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise ValueError(f"Body is not valid JSON: {e}")

    def _handle_add_process_route(self):
        try:
            body = self._read_json_body()
            pid, entry = normalise_new_process(body)
            queries = read_queries()
            if pid in queries:
                self._json(409, {
                    "ok": False,
                    "error": f"Process '{pid}' already exists.",
                })
                return
            queries[pid] = entry
            write_queries_atomic(queries)
            self._json(201, {
                "ok": True,
                "process_id": pid,
                "process": {
                    "id": pid,
                    "label": entry["label"],
                    "description": entry.get("description", ""),
                },
            })
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"ok": False, "error": str(e)})

    # ----- static files -----
    def _serve_static(self, rel: str):
        rel = unquote(rel).lstrip("/")
        if not rel or ".." in rel.split("/"):
            self._json(404, {"ok": False, "error": "Not found"})
            return
        file_path = (STATIC_DIR / rel).resolve()
        try:
            file_path.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self._json(404, {"ok": False, "error": "Not found"})
            return
        if not file_path.is_file():
            self._json(404, {"ok": False, "error": f"Static not found: {rel}"})
            return
        mime = STATIC_MIME.get(file_path.suffix.lower(), "application/octet-stream")
        data = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    # ----- core -----
    def _serve_index(self):
        queries = read_queries()
        processes = build_processes(queries)
        dashboard_as_of = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        body = render_template(processes, dashboard_as_of).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _handle_sanity(self, process_id: str) -> dict:
        queries = read_queries()
        if process_id not in queries:
            raise KeyError(process_id)
        entry = queries[process_id]

        title = render_title(process_id, entry)
        charts = entry.get("charts") or []
        variant = entry.get("variant") or ""
        columns = entry.get("columns") or []
        thresholds = entry.get("thresholds") or []
        dataset_sqls = entry.get("datasets") or {}

        if demo_mode_enabled():
            demo = read_json(DEMO_DATA_PATH)
            rows = demo.get(process_id, [])
            demo_datasets = demo.get(process_id + "__datasets", {}) if isinstance(
                demo.get(process_id + "__datasets"), dict
            ) else {}
            return {
                "ok": True,
                "process_id": process_id,
                "title": title,
                "rows": rows,
                "row_count": len(rows),
                "charts": charts,
                "variant": variant,
                "columns": columns,
                "thresholds": thresholds,
                "datasets": demo_datasets,
                "demo": True,
            }

        sql = (entry.get("sql") or "").strip()
        if not sql:
            raise RuntimeError(
                f"No SQL configured for process '{process_id}' in queries.json"
            )
        fallbacks = entry.get("sql_fallbacks") or []
        if not isinstance(fallbacks, list):
            fallbacks = []

        # Reuse a single connection for the main query + any dataset queries.
        conn = connect_to_oracle()
        try:
            rows, sql_used = _run_query_with_fallbacks(conn, sql, fallbacks)
            datasets: dict = {}
            for name, ds_sql in dataset_sqls.items():
                ds_sql = (ds_sql or "").strip()
                if not ds_sql:
                    continue
                try:
                    datasets[name] = _run_query(conn, ds_sql)
                except Exception as ds_err:  # noqa: BLE001
                    traceback.print_exc()
                    # Keep the main result usable even if one extra dataset fails.
                    datasets[name] = {"error": str(ds_err)}
        finally:
            conn.close()

        return {
            "ok": True,
            "process_id": process_id,
            "title": title,
            "rows": rows,
            "row_count": len(rows),
            "charts": charts,
            "variant": variant,
            "columns": columns,
            "thresholds": thresholds,
            "datasets": datasets,
            "demo": False,
            "sql_used": sql_used,
            "build": SERVER_BUILD,
        }

    def _handle_diag(self, process_id: str):
        """Try primary SQL + built-in candidates; return per-SQL pass/fail."""
        try:
            queries = read_queries()
            entry = queries.get(process_id, {})
            primary = (entry.get("sql") or "").strip()
            configured_fb = entry.get("sql_fallbacks") or []
            if not isinstance(configured_fb, list):
                configured_fb = []

            # Extra discovery candidates for password-expiry style objects.
            discovery = [
                "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
                "from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 5",
                "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
                "from fx_dnc.PASSWORD_EXPIRY@PRDK6ADM where rownum <= 5",
                "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
                "from fx_dnc.PASSWORD_EXPIRY_TGM@PRDK6ADM where rownum <= 5",
                "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
                "from fx_dnc.TMP_PASSWORD_EXPIRY@PRDK6ADM where rownum <= 5",
                "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
                "from PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 5",
                "select owner, object_name, object_type from all_objects@PRDK6ADM "
                "where upper(object_name) like '%PASSWORD%EXPIR%' "
                "order by object_type, object_name",
                "select owner, object_name, object_type from all_objects@PRDK6ADM "
                "where upper(object_name) like '%PASS%EXP%' "
                "order by object_type, object_name",
            ]

            # De-dupe while preserving order.
            seen = set()
            candidates = []
            for sql in [primary] + list(configured_fb) + discovery:
                sql = (sql or "").strip()
                if not sql or sql in seen:
                    continue
                seen.add(sql)
                candidates.append(sql)

            results = []
            conn = connect_to_oracle()
            try:
                for sql in candidates:
                    try:
                        rows = _run_query(conn, sql)
                        sample = rows[:3] if isinstance(rows, list) else []
                        results.append({
                            "ok": True,
                            "row_count": len(rows) if isinstance(rows, list) else 0,
                            "columns": list(rows[0].keys()) if rows else [],
                            "sample": sample,
                            "sql": sql,
                        })
                    except Exception as e:  # noqa: BLE001
                        results.append({
                            "ok": False,
                            "error": str(e),
                            "sql": sql,
                        })
            finally:
                conn.close()

            working = [r["sql"] for r in results if r.get("ok")]
            self._json(200, {
                "ok": True,
                "process_id": process_id,
                "build": SERVER_BUILD,
                "working_count": len(working),
                "working_sql": working,
                "results": results,
            })
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {
                "ok": False,
                "error": str(e),
                "process_id": process_id,
                "build": SERVER_BUILD,
            })

    # ----- util -----
    def _json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


# ------------------------------------------------------------------ main

def main():
    load_dotenv(ENV_PATH)
    host = os.environ.get("FLASK_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))

    cred_file = os.environ.get("ORACLE_CRED_FILE", DEFAULT_CRED_FILE)
    mode = "DEMO (no Oracle needed)" if demo_mode_enabled() else "LIVE (Oracle)"
    driver = ORA_DRIVER_NAME or "none"
    print(f"Sanity dashboard starting in {mode} mode")
    print(f"Oracle driver     : {driver} (available={ORACLE_AVAILABLE})")
    print(f"Oracle creds file : {cred_file}")
    print(f"Open: http://127.0.0.1:{port}  (binding on {host}:{port})")

    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()
