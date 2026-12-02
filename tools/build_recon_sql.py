"""
Build the RECON_UTILITY per-CU SQL (Option B) and patch it into queries.json.

Edit SERVERS, TABLE, and PREDICATE below to match your environment, then run:

    python3 tools/build_recon_sql.py

It writes the generated UNION-ALL SQL into queries.json > RECON_UTILITY > sql.
You do NOT need to restart the server — the next click on "Recon utility"
reloads queries.json automatically.
"""

import json
from pathlib import Path

# ------------ EDIT THIS SECTION -------------------------------------------

# Full list of CUs your dashboard should query.
# String-sort order matches the RECON image (PDK... before PRDK...).
SERVERS = (
    [f"PDK6CU{i}" for i in range(10, 51) if i not in (22, 24, 47)]
    + [f"PRDK6CU{i}" for i in range(1, 10)]
)

# Schema.table (without the @link suffix — the script appends it per CU).
TABLE = "arbor.bh_recon_stag"

# WHERE clause (e.g. "status = 0 AND recon_date = TRUNC(SYSDATE)-1").
PREDICATE = "status = 0"

# --------------------------------------------------------------------------

BASE = Path(__file__).resolve().parent.parent
QUERIES_PATH = BASE / "queries.json"


def build_sql(servers, table, predicate):
    parts = []
    for s in servers:
        parts.append(
            f"SELECT '{s}' AS server, COUNT(*) AS recon_count "
            f"FROM {table}@{s} WHERE {predicate}"
        )
    return " UNION ALL ".join(parts) + " ORDER BY server"


def main():
    sql = build_sql(SERVERS, TABLE, PREDICATE)
    data = json.loads(QUERIES_PATH.read_text(encoding="utf-8"))
    if "RECON_UTILITY" not in data:
        raise SystemExit("RECON_UTILITY not found in queries.json")
    data["RECON_UTILITY"]["sql"] = sql
    QUERIES_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Patched RECON_UTILITY.sql for {len(SERVERS)} servers.")
    print("Preview:")
    print("  " + sql[:300] + ("..." if len(sql) > 300 else ""))


if __name__ == "__main__":
    main()
