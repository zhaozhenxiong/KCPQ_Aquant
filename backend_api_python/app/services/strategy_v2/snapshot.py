"""Content-addressed market-data snapshots for reproducible backtests."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
from datetime import date, datetime
from typing import Any

import pandas as pd
import math

from app.services.fundamental_data import FUNDAMENTAL_FIELDS
from app.services.cn_reference_data import REFERENCE_FIELDS


SNAPSHOT_COLUMNS = (
    "open", "high", "low", "close", "volume", "amount", "previous_close",
    "adjustment_factor", "adjust", "board", "is_st", "listing_day_index",
    "suspended", "is_suspended", "limit_up", "limit_down",
    "limit_up_price", "limit_down_price", "source",
) + FUNDAMENTAL_FIELDS + REFERENCE_FIELDS + (
    "closed_at", "available_at", "ingested_at", "availability_basis", "historical_pit_coverage",
    "adjustment_factors_available", "trading_status_verified", "previous_close_basis", "data_kind",
)
_BASE_COLUMN_COUNT = 5


class MarketDataSnapshotStore:
    def __init__(self, root: Path | str | None = None) -> None:
        configured = root or os.getenv("BACKTEST_SNAPSHOT_DIR") or "data/backtest_snapshots"
        self.root = Path(configured)

    def save(self, frame: pd.DataFrame) -> dict[str, Any]:
        payload = canonical_frame_bytes(frame)
        snapshot_id = hashlib.sha256(payload).hexdigest()
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"{snapshot_id}.json.gz"
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=self.root, prefix=f"{snapshot_id}.", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
            try:
                with gzip.open(temporary, "wb", compresslevel=6) as handle:
                    handle.write(payload)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        document = json.loads(payload)
        if 'referenceTimeline' in document:
            snapshot_format = 'strategy-v2-reference-market-json-gzip-v4'
        elif any(column in FUNDAMENTAL_FIELDS for column in document["columns"]) or "fundamentalProvenance" in document:
            snapshot_format = "strategy-v2-pit-market-json-gzip-v3"
        elif len(document["columns"]) <= _BASE_COLUMN_COUNT:
            snapshot_format = "strategy-v2-ohlcv-json-gzip-v1"
        else:
            snapshot_format = "strategy-v2-cn-market-json-gzip-v2"
        return {
            "snapshotId": snapshot_id,
            "snapshotFormat": snapshot_format,
        }

    def load(self, snapshot_id: str) -> pd.DataFrame:
        normalized = str(snapshot_id or "").strip().lower()
        if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
            raise ValueError("strategyV2.snapshotIdInvalid")
        path = self.root / f"{normalized}.json.gz"
        with gzip.open(path, "rb") as handle:
            payload = handle.read()
        if hashlib.sha256(payload).hexdigest() != normalized:
            raise ValueError("strategyV2.snapshotHashMismatch")
        document = json.loads(payload.decode("utf-8"))
        columns = [str(item) for item in document["columns"]]
        rows = document["rows"]
        index = pd.to_datetime([int(row[0]) for row in rows], unit="ns")
        frame = pd.DataFrame(
            [list(row[1:]) for row in rows],
            index=index,
            columns=columns,
        )
        if "fundamentalProvenance" in document:
            frame.attrs["fundamental_provenance"] = document["fundamentalProvenance"]
        if 'referenceTimeline' in document:
            frame.attrs['reference_timeline'] = document['referenceTimeline']
        return frame


def _snapshot_value(value: Any) -> Any:
    if value is None or (not isinstance(value, (str, bytes, bool)) and pd.isna(value)):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return value
    if hasattr(value, "item"):
        scalar = value.item()
        if scalar is not value:
            return _snapshot_value(scalar)
    if isinstance(value, (str, bytes)):
        return value.decode("utf-8") if isinstance(value, bytes) else value
    if math.isfinite(float(value)):
        return float(value)
    return None


def canonical_frame_bytes(frame: pd.DataFrame) -> bytes:
    columns = [column for column in SNAPSHOT_COLUMNS if column in frame.columns]
    normalized = frame.loc[:, columns].copy().sort_index()
    normalized = normalized[~normalized.index.duplicated(keep="last")]
    rows = []
    for timestamp, values in normalized.iterrows():
        rows.append([
            int(pd.Timestamp(timestamp).value),
            *[_snapshot_value(values[column]) for column in columns],
        ])
    document = {"columns": columns, "rows": rows}
    if "fundamental_provenance" in frame.attrs:
        # Canonicalize mapping keys without changing legacy snapshot bytes.
        document["fundamentalProvenance"] = json.loads(json.dumps(
            frame.attrs["fundamental_provenance"], sort_keys=True, allow_nan=False,
        ))
    if 'reference_timeline' in frame.attrs:
        document['referenceTimeline'] = json.loads(json.dumps(frame.attrs['reference_timeline'],sort_keys=True,allow_nan=False))
    return json.dumps(
        document,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
