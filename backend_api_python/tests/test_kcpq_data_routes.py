"""Tests for authenticated KCPQ local-data management routes."""

from __future__ import annotations

import io


def _verified_role(monkeypatch, role="admin"):
    import app.utils.auth as auth

    monkeypatch.setattr(
        auth,
        "verify_token",
        lambda token: {
            "sub": role,
            "user_id": 1,
            "_verified_username": role,
            "_verified_user_role": role,
        },
    )


def test_data_status_requires_authentication(client):
    response = client.get("/api/kcpq/data/status")
    assert response.status_code == 401


def test_demo_and_import_require_admin_role(client, monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "cn.db"))
    _verified_role(monkeypatch, "user")
    headers = {"Authorization": "Bearer user-token"}
    assert (
        client.post(
            "/api/kcpq/data/demo", json={"days": 20}, headers=headers
        ).status_code
        == 403
    )
    assert client.post("/api/kcpq/data/import", headers=headers).status_code == 403


def test_status_demo_csv_import_and_klines(client, monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "cn.db"))
    monkeypatch.setenv("KCPQ_CN_DATA_MODE", "local")
    _verified_role(monkeypatch)
    headers = {"Authorization": "Bearer admin-token"}

    status = client.get("/api/kcpq/data/status", headers=headers)
    assert status.status_code == 200
    assert status.get_json()["data"]["bar_count"] == 0
    assert status.get_json()["data"]["mode"] == "local"

    demo = client.post(
        "/api/kcpq/data/demo",
        json={"days": 20, "end_date": "2025-12-31"},
        headers=headers,
    )
    assert demo.status_code == 200
    assert demo.get_json()["data"]["rows_written"] == 60
    assert demo.get_json()["data"]["data_kind"] == "synthetic"

    csv_body = (
        "day,symbol,open,high,low,close,volume,amount,previous_close\n"
        "2025-01-02,000001.SZ,10,10.5,9.9,10.2,1000,10200,10\n"
    )
    imported = client.post(
        "/api/kcpq/data/import",
        data={"file": (io.BytesIO(csv_body.encode()), "bars.csv")},
        content_type="multipart/form-data",
        headers=headers,
    )
    assert imported.status_code == 200
    assert imported.get_json()["data"]["rows_written"] == 1

    bars = client.get("/api/kcpq/data/klines?symbol=000001.SZ&limit=5", headers=headers)
    assert bars.status_code == 200
    assert bars.get_json()["data"]
    assert bars.get_json()["data"][-1]["close"] > 0
    assert bars.get_json()["data"][-1]["source"] == "synthetic-demo"


def test_import_rejects_missing_file_and_invalid_demo_options(
    client, monkeypatch, tmp_path
):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "cn.db"))
    _verified_role(monkeypatch)
    headers = {"Authorization": "Bearer admin-token"}
    assert client.post("/api/kcpq/data/import", headers=headers).status_code == 400
    assert (
        client.post(
            "/api/kcpq/data/demo", json={"days": "bad"}, headers=headers
        ).status_code
        == 400
    )


def test_online_import_and_observations_require_admin(client, monkeypatch):
    _verified_role(monkeypatch, "user")
    headers = {"Authorization": "Bearer user-token"}
    assert (
        client.post(
            "/api/kcpq/data/online-import", json={}, headers=headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/kcpq/data/observations", json={"rows": []}, headers=headers
        ).status_code
        == 403
    )


def test_online_import_receipt_poll_and_retry_are_user_scoped(client, monkeypatch):
    from app.services import cn_market_import_jobs as jobs

    _verified_role(monkeypatch)
    headers = {"Authorization": "Bearer admin-token", "Idempotency-Key": "http-test"}
    calls = []
    monkeypatch.setattr(
        jobs,
        "start_job",
        lambda user_id, payload, key: calls.append((user_id, payload, key))
        or {"job_id": 7, "status": "queued"},
    )
    monkeypatch.setattr(
        jobs,
        "status_for",
        lambda user_id, job_id: {"id": job_id, "status": "complete", "items": []},
    )
    monkeypatch.setattr(
        jobs,
        "retry_failed",
        lambda user_id, job_id: {"job_id": job_id, "status": "queued"},
    )
    result = client.post(
        "/api/kcpq/data/online-import", json={"symbols": ["600000.SH"]}, headers=headers
    )
    assert result.status_code == 200
    assert calls == [(1, {"symbols": ["600000.SH"]}, "http-test")]
    assert (
        client.get("/api/kcpq/data/online-import/7", headers=headers).get_json()[
            "data"
        ]["status"]
        == "complete"
    )
    assert (
        client.post("/api/kcpq/data/online-import/7/retry", headers=headers).get_json()[
            "data"
        ]["job_id"]
        == 7
    )
    assert (
        client.post(
            "/api/kcpq/data/online-import", json=[], headers=headers
        ).status_code
        == 400
    )


def test_observation_import_and_timeframe_errors(client, monkeypatch, tmp_path):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "cn.db"))
    _verified_role(monkeypatch)
    headers = {"Authorization": "Bearer admin-token"}
    assert (
        client.post(
            "/api/kcpq/data/observations", json={"rows": []}, headers=headers
        ).status_code
        == 400
    )
    assert (
        client.post("/api/kcpq/data/observations", json=[], headers=headers).status_code
        == 400
    )
    response = client.post(
        "/api/kcpq/data/observations",
        json={
            "rows": [
                {
                    "symbol": "600000.SH",
                    "price": 10,
                    "observed_at": "2025-11-03T10:00:00+08:00",
                    "source": "test-feed",
                    "data_kind": "synthetic",
                }
            ]
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert response.get_json()["data"]["rows_written"] == 1
    result = client.get(
        "/api/kcpq/data/observations?symbol=600000.SH", headers=headers
    ).get_json()
    assert result["data"]["observation"]["price"] == 10
    assert (
        client.get(
            "/api/kcpq/data/klines?symbol=600000.SH&timeframe=invalid", headers=headers
        ).status_code
        == 400
    )


def test_csv_import_preserves_explicit_synthetic_provenance(
    client, monkeypatch, tmp_path
):
    monkeypatch.setenv("KCPQ_CN_DATA_DB", str(tmp_path / "cn.db"))
    _verified_role(monkeypatch)
    headers = {"Authorization": "Bearer admin-token"}
    body = (
        "day,open,high,low,close,volume,previous_close\n2025-11-03,10,11,9,10,100,10\n"
    )
    response = client.post(
        "/api/kcpq/data/import",
        data={
            "file": (io.BytesIO(body.encode()), "bars.csv"),
            "symbol": "600000.SH",
            "source": "synthetic-wall-clock-acceptance",
        },
        headers=headers,
    )
    assert response.status_code == 200
    rows = client.get(
        "/api/kcpq/data/klines?symbol=600000.SH", headers=headers
    ).get_json()["data"]
    assert rows[0]["source"] == "synthetic-wall-clock-acceptance"
    assert rows[0]["data_kind"] == "synthetic"
    assert (
        client.post(
            "/api/kcpq/data/import",
            data={
                "file": (io.BytesIO(body.encode()), "bars.csv"),
                "symbol": "600000.SH",
                "source": "bad source",
            },
            headers=headers,
        ).status_code
        == 400
    )


def test_bounded_forward_and_backward_cursors_preserve_adjacent_minutes(client, monkeypatch, tmp_path):
    from app.data_sources.local_cn_stock import LocalCNStockStore
    monkeypatch.setenv('KCPQ_CN_DATA_DB', str(tmp_path / 'cursors.db'))
    _verified_role(monkeypatch)
    store = LocalCNStockStore()
    store.write_minute_bars([
        {'time': f'2026-11-13T09:{minute}:00+08:00', 'open':10,'high':10,'low':10,'close':10,'volume':0,'amount':0}
        for minute in range(30, 35)
    ], symbol='600000.SH')
    headers = {'Authorization': 'Bearer test'}
    path = '/api/kcpq/data/klines?symbol=600000.SH&timeframe=1m&limit=2'
    first = client.get(path, headers=headers).get_json()
    assert first['meta']['missing_ranges'] == []
    second = client.get(path + '&before_time=' + str(first['meta']['next_before_time']), headers=headers).get_json()
    assert first['data'][0]['time'] - second['data'][-1]['time'] == 60
    start = second['data'][0]['time']
    forward = client.get(path + '&after_time=' + str(start), headers=headers).get_json()
    following = client.get(path + '&after_time=' + str(forward['meta']['next_after_time']), headers=headers).get_json()
    assert len(forward['data']) == 2 and following['data'][0]['time'] - forward['data'][-1]['time'] == 60
    with store._connect() as connection:
        connection.execute("DELETE FROM minute_bars WHERE symbol='600000.SH' AND time=?", (start + 60,))
    gap = client.get(path.replace('limit=2', 'limit=5'), headers=headers).get_json()['meta']['missing_ranges']
    assert gap == [{'start_time': start + 60, 'end_time': start + 60, 'reason': 'unverified_missing_session'}]


def test_exchange_roster_upload_requires_admin_and_publishes_original_evidence(client, monkeypatch, tmp_path):
    import json
    monkeypatch.setenv('KCPQ_CN_PRODUCTION_DB', str(tmp_path / 'master.db'))
    _verified_role(monkeypatch, 'user')
    path = '/api/kcpq/data/mainboard-catalog/import'
    assert client.post(path, headers={'Authorization':'Bearer user'}).status_code == 403
    _verified_role(monkeypatch)
    headers = {'Authorization':'Bearer admin'}
    rows = [{'A_STOCK_CODE':f'{600000+i:06d}','COMPANY_ABBR':'Example','STOCK_TYPE':'1','LIST_BOARD':'1','LIST_DATE':'19980122','DELIST_DATE':'-'} for i in range(500)]
    raw = json.dumps({'result':rows}).encode()
    result = client.post(path, data={'source_kind':'sse_mainboard','data_profile':'production','file':(io.BytesIO(raw),'source.json')},headers=headers)
    assert result.status_code == 200
    receipt = result.get_json()['data']
    assert receipt['catalog']['listed_symbol_count']==500
    import hashlib
    assert receipt['capture']['response_sha256']==hashlib.sha256(raw).hexdigest()
