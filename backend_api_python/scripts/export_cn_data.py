#!/usr/bin/env python3
"""Publish a transactionally consistent portable CN market warehouse and manifest."""

from datetime import datetime, timezone
from contextlib import closing
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.cn_data_profiles import profile_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["production", "acceptance", "legacy"], default="production")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    source = profile_path(args.profile)
    target = args.output.expanduser().resolve()
    if target == source:
        parser.error("The export target must differ from the live warehouse")
    if target.exists() and not args.replace:
        parser.error("The export target exists. Use --replace for an intentional replacement")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".db.tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        membership = {}
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=30)) as reader:
            with closing(sqlite3.connect(temporary)) as writer:
                reader.backup(writer, pages=4096, sleep=0.1)
                # Compact only the detached export, preserving the live warehouse.
                writer.execute("VACUUM")
                if writer.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Export integrity check failed")
                registry = writer.execute("SELECT 1 FROM sqlite_master WHERE name='cn_security_registry'").fetchone()
                if registry:
                    rows = writer.execute("SELECT metadata_json FROM cn_security_registry WHERE active=1").fetchall()
                    states = [json.loads(row[0]).get("listing_status", "unverified") for row in rows]
                    membership = {
                        "listed": states.count("listed"),
                        "delisted": states.count("delisted"),
                        "unverified": len(states) - states.count("listed") - states.count("delisted"),
                    }
                counts = {
                    table: writer.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in ("securities", "daily_bars", "minute_bars")
                }
        with temporary.open("rb") as handle:
            content_hash = hashlib.file_digest(handle, "sha256").hexdigest()
        os.replace(temporary, target)
        manifest = {
            "data_profile": args.profile,
            "source_database": str(source),
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "sha256": content_hash,
            "bytes": target.stat().st_size,
            "counts": counts,
            "listing_status_counts": membership,
            "historical_listing_status_coverage": "latest_exchange_revision_only" if membership else "unverified",
            "historical_pit_coverage": "partial",
        }
        target.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(json.dumps(manifest))
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
