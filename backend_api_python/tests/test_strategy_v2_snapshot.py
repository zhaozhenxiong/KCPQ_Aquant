import pandas as pd
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json

from app.services.strategy_v2.snapshot import MarketDataSnapshotStore, canonical_frame_bytes


def test_snapshot_round_trip_is_content_addressed_and_exact(tmp_path):
    index = pd.date_range("2026-01-01", periods=3, freq="4h")
    frame = pd.DataFrame({
        "open": [100.1, 101.2, 102.3],
        "high": [101.1, 102.2, 103.3],
        "low": [99.1, 100.2, 101.3],
        "close": [100.8, 101.9, 102.7],
        "volume": [10.0, 11.0, 12.0],
    }, index=index)
    store = MarketDataSnapshotStore(tmp_path)

    first = store.save(frame)
    second = store.save(frame.copy())
    restored = store.load(first["snapshotId"])

    assert first == second
    assert canonical_frame_bytes(restored) == canonical_frame_bytes(frame)
    assert len(list(tmp_path.glob("*.json.gz"))) == 1


def test_cn_snapshot_preserves_execution_rules_and_source_metadata(tmp_path):
    index = pd.date_range("2025-01-02", periods=2, freq="D")
    frame = pd.DataFrame({
        "open": [10.0, 11.0],
        "high": [10.2, 11.0],
        "low": [9.9, 11.0],
        "close": [10.1, 11.0],
        "volume": [1000.0, 0.0],
        "amount": [10100.0, 0.0],
        "previous_close": [10.0, 10.1],
        "adjustment_factor": [1.0, 1.1],
        "board": ["MAIN", "MAIN"],
        "is_st": [False, True],
        "suspended": [False, True],
        "limit_up_price": [11.0, 10.61],
        "limit_down_price": [9.0, 9.6],
        "source": ["synthetic-demo", "synthetic-demo"],
    }, index=index)
    store = MarketDataSnapshotStore(tmp_path)

    saved = store.save(frame)
    restored = store.load(saved["snapshotId"])

    assert saved["snapshotFormat"] == "strategy-v2-cn-market-json-gzip-v2"
    assert canonical_frame_bytes(restored) == canonical_frame_bytes(frame)
    assert bool(restored.iloc[-1]["suspended"]) is True
    assert restored.iloc[-1]["source"] == "synthetic-demo"
    assert restored.iloc[-1]["limit_up_price"] == 10.61


def test_fundamental_values_and_revision_provenance_change_snapshot_identity(tmp_path):
    frame = pd.DataFrame({"open": [10.0], "close": [10.0], "net_income": [20.0],
                          "shares_outstanding": [10.0]}, index=pd.to_datetime(["2025-04-30"]))
    frame.attrs["fundamental_provenance"] = [{"id": 1, "revision_id": "first", "available_at": "2025-04-30T10:00:00Z"}]
    store = MarketDataSnapshotStore(tmp_path)
    original = store.save(frame)
    changed_value = frame.copy()
    changed_value["net_income"] = 30
    assert store.save(changed_value)["snapshotId"] != original["snapshotId"]
    changed_revision = frame.copy()
    changed_revision.attrs["fundamental_provenance"] = [{"id": 2, "revision_id": "second", "available_at": "2025-04-30T10:00:00Z"}]
    assert store.save(changed_revision)["snapshotId"] != original["snapshotId"]
    restored = store.load(original["snapshotId"])
    assert original["snapshotFormat"] == "strategy-v2-pit-market-json-gzip-v3"
    assert restored.iloc[0]["net_income"] == 20
    assert restored.attrs["fundamental_provenance"] == frame.attrs["fundamental_provenance"]
    assert canonical_frame_bytes(restored) == canonical_frame_bytes(frame)


def test_legacy_ohlcv_snapshot_remains_readable_and_keeps_its_hash(tmp_path):
    document = {"columns": ["open", "high", "low", "close", "volume"],
                "rows": [[1735776000000000000, 10.0, 11.0, 9.0, 10.0, 100.0]]}
    payload = json.dumps(document, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode()
    snapshot_id = hashlib.sha256(payload).hexdigest()
    with gzip.open(tmp_path / f"{snapshot_id}.json.gz", "wb") as handle:
        handle.write(payload)
    store = MarketDataSnapshotStore(tmp_path)
    restored = store.load(snapshot_id)
    assert canonical_frame_bytes(restored) == payload
    assert store.save(restored)["snapshotId"] == snapshot_id


def test_parallel_same_content_snapshot_writers_are_idempotent(tmp_path):
    frame = pd.DataFrame({"open": [10.0], "close": [10.0]}, index=pd.to_datetime(["2025-04-30"]))
    store = MarketDataSnapshotStore(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        saved = list(pool.map(lambda _: store.save(frame), range(8)))
    assert len({result["snapshotId"] for result in saved}) == 1
    assert len(list(tmp_path.glob("*.json.gz"))) == 1
    assert not list(tmp_path.glob("*.tmp"))
