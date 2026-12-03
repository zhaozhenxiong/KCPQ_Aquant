"""Legacy market catalog synchronization remains disabled."""

from app.services import market_catalog_sync


def test_manual_and_boot_sync_are_disabled_without_database_access(monkeypatch):
    monkeypatch.setattr(
        market_catalog_sync,
        "get_db_connection",
        lambda: (_ for _ in ()).throw(AssertionError("database should not be queried")),
    )

    expected = {"started": False, "reason": "only_cn_us_equities_supported"}
    assert market_catalog_sync.start_market_catalog_sync() == expected
    assert market_catalog_sync.start_market_catalog_sync_on_boot() == expected


def test_queued_legacy_sync_is_retired_without_fetching(monkeypatch):
    completed = {}
    monkeypatch.setattr(
        market_catalog_sync,
        "_finish_run",
        lambda run_id, status, result: completed.update(
            run_id=run_id, status=status, result=result,
        ),
    )

    market_catalog_sync._run_sync(17)

    assert completed["run_id"] == 17
    assert completed["status"] == "success"
    assert completed["result"]["status"] == "disabled"
    assert completed["result"]["supported_markets"] == ["CNStock", "USStock"]
    assert completed["result"]["rows"] == 0


def test_inline_sync_marks_a_claimed_legacy_run_disabled(monkeypatch):
    monkeypatch.setattr(market_catalog_sync, "_claim_run", lambda _trigger: 23)
    monkeypatch.setattr(market_catalog_sync, "_run_sync", lambda run_id: None)

    assert market_catalog_sync.run_market_catalog_sync_inline() == {
        "started": True,
        "run_id": 23,
        "status": "disabled",
    }
