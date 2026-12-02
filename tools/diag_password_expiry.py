#!/usr/bin/env python3
"""Diagnose ORA-01722 on PASSWORD_EXPIRY_ALERT.

Run on the Linux box that already has cx_Oracle + oracle_password.txt:

    cd ~/sanity
    python3.9 tools/diag_password_expiry.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import serve_stdlib as s  # noqa: E402

CANDIDATES = [
    (
        "plain select (original)",
        "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
        "from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 3",
    ),
    (
        "no ORDER BY",
        "select USERID, USER_TYPE, SERVER, EXPIRY, CHANGE_DT, REMARKS "
        "from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 3",
    ),
    (
        "USERID only",
        "select USERID from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 3",
    ),
    (
        "EXPIRY only",
        "select EXPIRY from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 3",
    ),
    (
        "CHANGE_DT only",
        "select CHANGE_DT from fx_dnc.PASSWORD_EXPIRY_ALERT@PRDK6ADM where rownum <= 3",
    ),
    (
        "list matching objects",
        "select owner, object_name, object_type from all_objects@PRDK6ADM "
        "where upper(object_name) like '%PASSWORD%EXPIR%' "
        "order by object_type, object_name",
    ),
]


def main() -> int:
    print("Connecting…")
    conn = s.connect_to_oracle()
    cur = conn.cursor()
    print("Connected.\n")
    ok_sql = None
    for label, sql in CANDIDATES:
        print("=" * 60)
        print(f"TRY: {label}")
        print(f"SQL: {sql}")
        try:
            cur.execute(sql)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
            print(f"OK  cols={cols}  rows={len(rows)}")
            for r in rows[:3]:
                print("   ", r)
            if ok_sql is None and "PASSWORD_EXPIRY_ALERT" in sql and "USERID" in sql:
                ok_sql = sql
        except Exception as e:  # noqa: BLE001
            print(f"FAIL: {e}")
        print()
    cur.close()
    conn.close()
    if ok_sql:
        print("Suggested SQL for queries.json:")
        print(ok_sql.replace(" where rownum <= 3", " order by USERID"))
    else:
        print(
            "No working SELECT against PASSWORD_EXPIRY_ALERT. "
            "Check the 'list matching objects' result above for the real table name."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
