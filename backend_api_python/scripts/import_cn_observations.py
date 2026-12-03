"""Import explicit timestamped market or synthetic inputs for virtual trading."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.cn_execution_context import CNMarketObservationStore


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, help="Market warehouse, defaults to KCPQ_CN_DATA_DB")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--json", type=Path, help="JSON array of observations or daily status records")
    source.add_argument("--csv", type=Path, help="CSV observations or daily status records")
    source.add_argument("--status", action="store_true", help="Show market-input counts")
    args = parser.parse_args()
    store = CNMarketObservationStore(args.db)
    if args.status:
        print(json.dumps(store.coverage(), ensure_ascii=False))
        return 0
    if args.json:
        rows = json.loads(args.json.read_text(encoding="utf-8-sig"))
        if not isinstance(rows, list):
            parser.error("JSON input must be an array")
    else:
        with args.csv.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    report = store.import_rows(rows)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["rows_rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
