#!/usr/bin/env python3
"""Apply the explicit nullable-previous-close market schema migration."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.cn_data_profiles import profile_path


def migrate(path):
    if not Path(path).is_file():
        raise ValueError("Daily warehouse schema is not initialized")
    ddl = (Path(__file__).resolve().parents[1] / "migrations/sqlite/20261115_nullable_previous_close.sql").read_text()
    with closing(sqlite3.connect(path, timeout=60)) as connection:
        columns = connection.execute("PRAGMA table_info(daily_bars)").fetchall()
        if not columns:
            raise ValueError("Daily warehouse schema is not initialized")
        previous = next(row for row in columns if row[1] == "previous_close")
        if not previous[3]:
            return {"status": "already_applied"}
        # Foreign-key enforcement resumes after the atomic table replacement.
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("PRAGMA legacy_alter_table=ON")
        try:
            connection.execute("BEGIN IMMEDIATE")
            columns = connection.execute("PRAGMA table_info(daily_bars)").fetchall()
            if not next(row for row in columns if row[1] == "previous_close")[3]:
                connection.rollback()
                return {"status": "already_applied"}
            definitions = connection.execute(
                "SELECT sql FROM sqlite_master WHERE tbl_name='daily_bars' AND type IN ('index','trigger') AND sql IS NOT NULL"
            ).fetchall()
            count = connection.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0]
            connection.execute(ddl)
            target_columns = connection.execute("PRAGMA table_info(daily_bars_nullable)").fetchall()
            if [row[1] for row in columns] != [row[1] for row in target_columns]:
                raise ValueError("Market schema differs from the reviewed migration")
            names = ",".join('"' + row[1] + '"' for row in columns)
            connection.execute(f"INSERT INTO daily_bars_nullable({names}) SELECT {names} FROM daily_bars")
            if connection.execute("SELECT COUNT(*) FROM daily_bars_nullable").fetchone()[0] != count:
                raise RuntimeError("Market migration row count differs")
            connection.execute("DROP TABLE daily_bars")
            connection.execute("ALTER TABLE daily_bars_nullable RENAME TO daily_bars")
            for definition in definitions:
                connection.execute(definition[0])
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Market migration foreign-key check failed")
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA legacy_alter_table=OFF")
        return {"status": "applied", "preserved_daily_rows": count}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["production", "acceptance", "legacy"], default="production")
    args = parser.parse_args()
    print(json.dumps(migrate(profile_path(args.profile))))


if __name__ == "__main__":
    main()
