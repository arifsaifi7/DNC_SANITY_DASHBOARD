"""Seed sensible default `thresholds` arrays into every process in
queries.json so they all show up (and are editable) in the
Add/Modify modal of the dashboard.

Behaviour:
    * Idempotent – if a process already has a non-empty `thresholds`
      list, it is preserved untouched.
    * Atomic write with a one-shot .bak backup, exactly like the
      dashboard's own PUT/POST endpoints.
    * Colours match the hardcoded variant defaults in renderCell()
      so the dashboard's appearance does NOT change visually; the
      rules merely become user-editable from the GUI.

Usage:
    cd ~/sanity            # (the directory that holds queries.json)
    python3 tools/seed_default_thresholds.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
QUERIES = ROOT / "queries.json"
BAK = ROOT / "queries.json.seedbak"

# Palette – matches the CSS classes used by renderCell().
GREEN = "#b7f0a8"          # cnt-green
ORANGE = "#fed7aa"         # cnt-orange
DARK_ORANGE = "#fdba74"    # cnt-darkorange
RED = "#f8a5a5"            # cnt-red
BIP_GREEN = "#90EE90"      # variant-bip elap-green
BIP_YELLOW = "#EEE8AA"     # variant-bip elap-orange
BIP_RED = "#FF6347"        # variant-bip elap-red

# Default thresholds per process id. First rule that matches wins, so
# more severe rules MUST come first (higher numeric thresholds, "red"
# patterns before "warn" patterns, etc.).
SEEDS: dict[str, list[dict]] = {
    "RECON_UTILITY": [
        {"column": "RECON_COUNT", "op": ">",  "value": 10, "color": RED},
        {"column": "RECON_COUNT", "op": ">",  "value": 5,  "color": DARK_ORANGE},
        {"column": "RECON_COUNT", "op": ">",  "value": 1,  "color": ORANGE},
        {"column": "RECON_COUNT", "op": ">=", "value": 0,  "color": GREEN},
        # In case the SQL emits the bare COUNT alias instead of RECON_COUNT.
        {"column": "COUNT", "op": ">",  "value": 10, "color": RED},
        {"column": "COUNT", "op": ">",  "value": 5,  "color": DARK_ORANGE},
        {"column": "COUNT", "op": ">",  "value": 1,  "color": ORANGE},
    ],
    "NON_INSTANT_SMS": [
        {"column": "PENDENCY",  "op": ">",  "value": 10, "color": RED},
        {"column": "PENDENCY",  "op": ">",  "value": 0,  "color": ORANGE},
        {"column": "FAIL",      "op": ">=", "value": 1,  "color": RED},
        {"column": "SOL_FAIL",  "op": ">=", "value": 1,  "color": RED},
    ],
    "INSTANT_SMS": [
        {"column": "FAIL",     "op": ">=", "value": 1, "color": RED},
        {"column": "SOL_FAIL", "op": ">=", "value": 1, "color": RED},
    ],
    "THS_CORE": [
        {"column": "THS_STATUS",  "op": "like", "value": "%Not Running%", "color": RED},
        {"column": "THSU_STATUS", "op": "like", "value": "%Not Running%", "color": RED},
        {"column": "TBS_STATUS",  "op": "like", "value": "%Not Running%", "color": RED},
        {"column": "THR_STATUS",  "op": "like", "value": "%Not Running%", "color": RED},
        {"column": "THS_STATUS",  "op": "like", "value": "%Running Fine%", "color": GREEN},
        {"column": "THSU_STATUS", "op": "like", "value": "%Running Fine%", "color": GREEN},
        {"column": "TBS_STATUS",  "op": "like", "value": "%Running Fine%", "color": GREEN},
        {"column": "THR_STATUS",  "op": "like", "value": "%Running Fine%", "color": GREEN},
    ],
    "PAYMENT_NOTIFICATION": [
        {"column": "PENDING", "op": ">",  "value": 10, "color": RED},
        {"column": "PENDING", "op": ">",  "value": 0,  "color": ORANGE},
        {"column": "PENDING", "op": "==", "value": 0,  "color": GREEN},
        {"column": "FAILED",  "op": ">=", "value": 1,  "color": RED},
        {"column": "FAILED",  "op": "==", "value": 0,  "color": GREEN},
    ],
    "BIP_BE_BATCH": [
        # Mirrors bipElapClass() in renderCell exactly.
        {"column": "ELAP_TIME", "op": ">=", "value": 600, "color": BIP_RED},
        {"column": "ELAP_TIME", "op": ">",  "value": 400, "color": BIP_YELLOW},
        {"column": "ELAP_TIME", "op": "<=", "value": 400, "color": BIP_GREEN},
    ],
    "TREAT": [
        # End_time empty -> "No Account came" is handled by variant logic;
        # add an explicit COUNT tier so users can tune it.
        {"column": "COUNT",    "op": "==", "value": 0,   "color": RED},
        {"column": "COUNT",    "op": ">",  "value": 0,   "color": GREEN},
        {"column": "ELP_TIME", "op": ">=", "value": 600, "color": BIP_RED},
        {"column": "ELP_TIME", "op": ">",  "value": 400, "color": BIP_YELLOW},
        {"column": "ELP_TIME", "op": "<=", "value": 400, "color": BIP_GREEN},
    ],
    "CURE": [
        {"column": "COUNT", "op": "==", "value": 0, "color": RED},
        {"column": "COUNT", "op": ">",  "value": 0, "color": GREEN},
    ],
    "QUEUE": [
        {"column": "COUNT", "op": "==", "value": 0, "color": RED},
        {"column": "COUNT", "op": ">",  "value": 0, "color": GREEN},
    ],
    "IR_PACK_UTILITY": [
        {"column": "IRPACKU_FC", "op": ">",  "value": 0, "color": RED},
        {"column": "IRPACKU_FC", "op": "==", "value": 0, "color": GREEN},
    ],
    "THS_DAEMON": [
        {"column": "CNT", "op": ">",  "value": 10, "color": RED},
        {"column": "CNT", "op": ">",  "value": 5,  "color": DARK_ORANGE},
        {"column": "CNT", "op": ">",  "value": 1,  "color": ORANGE},
        {"column": "CNT", "op": "==", "value": 0,  "color": GREEN},
    ],
    "OCB_BATCH_PROCESSOR": [
        {"column": "CNT", "op": ">",  "value": 10, "color": RED},
        {"column": "CNT", "op": ">",  "value": 5,  "color": DARK_ORANGE},
        {"column": "CNT", "op": ">",  "value": 1,  "color": ORANGE},
        {"column": "CNT", "op": "==", "value": 0,  "color": GREEN},
    ],
    "LCO_TD": [
        {"column": "STATUS", "op": "like", "value": "%FAIL%",    "color": RED},
        {"column": "STATUS", "op": "like", "value": "%ERROR%",   "color": RED},
        {"column": "STATUS", "op": "like", "value": "%WARN%",    "color": ORANGE},
        {"column": "STATUS", "op": "like", "value": "%SUCCESS%", "color": GREEN},
        {"column": "STATUS", "op": "like", "value": "%OK%",      "color": GREEN},
    ],
}


def main() -> int:
    if not QUERIES.exists():
        print(f"queries.json not found at {QUERIES}", file=sys.stderr)
        return 1

    data = json.loads(QUERIES.read_text(encoding="utf-8"))

    seeded: list[str] = []
    skipped: list[str] = []
    missing: list[str] = []

    for pid, defaults in SEEDS.items():
        if pid not in data:
            missing.append(pid)
            continue
        entry = data[pid]
        existing = entry.get("thresholds")
        if isinstance(existing, list) and existing:
            skipped.append(pid)
            continue
        entry["thresholds"] = defaults
        seeded.append(pid)

    if not seeded:
        print("Nothing to do – every process already has thresholds defined.")
        if skipped:
            print("  preserved:", ", ".join(skipped))
        return 0

    # Atomic write with one rolling backup, matching write_queries_atomic()
    # in serve_stdlib.py.
    BAK.write_bytes(QUERIES.read_bytes())
    tmp = QUERIES.with_suffix(".json.seedtmp")
    tmp.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, QUERIES)

    print(f"Seeded default thresholds into {len(seeded)} process(es):")
    for pid in seeded:
        print(f"  + {pid}  ({len(SEEDS[pid])} rules)")
    if skipped:
        print(f"Preserved existing thresholds on {len(skipped)} process(es):")
        for pid in skipped:
            print(f"  = {pid}")
    if missing:
        print(f"Skipped {len(missing)} process(es) not present in queries.json:")
        for pid in missing:
            print(f"  ? {pid}")
    print(f"Backup written to {BAK.name}")
    print("Restart serve_stdlib.py (or just reload the page) to see them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
