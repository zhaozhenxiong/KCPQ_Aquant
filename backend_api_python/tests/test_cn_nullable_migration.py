"""Explicit SQLite schema migration preserves values, references and replay."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3

from scripts.migrate_cn_market import migrate
from app.data_sources.local_cn_stock import LocalCNStockStore, _SCHEMA


def test_nullable_migration_preserves_data_foreign_keys_indexes_and_is_idempotent(tmp_path):
    path = tmp_path / "legacy.db"
    legacy_schema = _SCHEMA.replace("previous_close REAL,", "previous_close REAL NOT NULL,")
    with sqlite3.connect(path) as connection:
        connection.executescript(legacy_schema)
    store = LocalCNStockStore(path)
    store.write_bars(
        [{"day": "2025-11-03", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 100, "previous_close": 9.9}],
        symbol="600000.SH",
    )
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "CREATE TABLE consumer_reference(symbol TEXT,day TEXT,FOREIGN KEY(symbol,day) REFERENCES daily_bars(symbol,day) ON DELETE CASCADE)"
        )
        connection.execute("INSERT INTO consumer_reference VALUES('600000.SH','2025-11-03')")
        connection.execute("CREATE VIEW existing_market_view AS SELECT * FROM daily_bars")
        before = connection.execute("SELECT * FROM daily_bars").fetchall()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: migrate(path)["status"], range(2)))
    assert sorted(statuses) == ["already_applied", "applied"]
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT * FROM daily_bars").fetchall() == before
        assert connection.execute("SELECT COUNT(*) FROM consumer_reference").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM existing_market_view").fetchone()[0] == 1
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("SELECT name FROM sqlite_master WHERE name='idx_daily_bars_time'").fetchone()
    store.write_bars(
        [{"day": "2025-11-04", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 100, "previous_close": None}],
        symbol="600000.SH",
        source="akshare-tencent",
    )
    row = store.get_kline("600000.SH", adjust="")[-1]
    assert row["previous_close"] is None and row["previous_close_basis"] == "unavailable"
    assert row["limit_up_price"] is None and row["limit_down_price"] is None
