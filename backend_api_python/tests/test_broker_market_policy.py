"""CNStock/USStock broker policy and execution-gate tests."""

import pytest

from app.services.broker_market_policy import (
    BROKER_MARKETS,
    LONG_ONLY_BROKERS,
    BOT_TYPE_MARKETS,
    LIVE_MARKET_CATEGORIES,
    allowed_bot_types,
    allowed_market_types,
    is_compatible_credential,
    is_long_only_broker,
    list_supported_brokers_for_market,
    to_dict,
    validate_strategy_config,
)


class TestHelpers:
    def test_is_long_only_broker(self):
        assert is_long_only_broker("ibkr") is True
        assert is_long_only_broker("ALPACA") is True
        assert is_long_only_broker("  tiger  ") is True
        assert is_long_only_broker("binance") is False
        assert is_long_only_broker(None) is False

    def test_only_us_equity_credentials_are_compatible(self):
        for broker in ("ibkr", "alpaca", "tiger", "webull"):
            assert is_compatible_credential(broker, "USStock") is True
            assert is_compatible_credential(broker, "Crypto") is False
            assert is_compatible_credential(broker, "HKStock") is False
        assert is_compatible_credential("binance", "Crypto") is False
        assert is_compatible_credential(None, "USStock") is False

    def test_allowed_market_types_are_us_equity_spot_only(self):
        for broker in ("ibkr", "alpaca", "tiger", "webull"):
            assert allowed_market_types(broker, "USStock") == {"spot"}
        assert allowed_market_types("binance", "Crypto") == set()
        assert allowed_market_types("ibkr", "CNStock") == set()

    def test_allowed_bot_types_per_market(self):
        assert allowed_bot_types("USStock") == {"dca", "trend"}
        for market in ("CNStock", "Crypto", "HKStock", "Forex"):
            assert allowed_bot_types(market) == set()

    def test_list_supported_brokers_for_market(self):
        assert list_supported_brokers_for_market("USStock") == {
            "ibkr", "alpaca", "tiger", "webull",
        }
        assert list_supported_brokers_for_market("Crypto") == set()
        assert list_supported_brokers_for_market("HKStock") == set()


class TestValidateLegalCombos:
    @pytest.mark.parametrize("exchange_id", ["ibkr", "alpaca", "tiger", "webull"])
    def test_us_equity_spot_long_is_valid(self, exchange_id):
        validate_strategy_config(
            exchange_id=exchange_id,
            market_category="USStock",
            market_type="spot",
            trade_direction="long",
        )

    def test_signal_mode_does_not_require_exchange(self):
        validate_strategy_config(
            exchange_id=None,
            market_category="USStock",
            market_type="spot",
            trade_direction="long",
            require_exchange=False,
        )


class TestValidateIllegalCombos:
    @pytest.mark.parametrize("market", ["CNStock", "Crypto", "HKStock", "Forex", "Futures", "MOEX"])
    def test_retired_or_analysis_only_market_is_rejected(self, market):
        with pytest.raises(ValueError, match="not supported for live trading"):
            validate_strategy_config(
                exchange_id="ibkr",
                market_category=market,
                market_type="spot",
                trade_direction="long",
            )

    def test_missing_exchange_when_required(self):
        with pytest.raises(ValueError, match="exchange_id is required"):
            validate_strategy_config(
                exchange_id="",
                market_category="USStock",
                require_exchange=True,
            )

    def test_removed_crypto_exchange_is_unknown(self):
        with pytest.raises(ValueError, match="Unknown exchange_id"):
            validate_strategy_config(
                exchange_id="binance",
                market_category="Crypto",
                market_type="swap",
            )

    @pytest.mark.parametrize("exchange_id", ["ibkr", "alpaca", "tiger", "webull"])
    def test_us_equity_short_is_rejected(self, exchange_id):
        with pytest.raises(ValueError, match="long-only"):
            validate_strategy_config(
                exchange_id=exchange_id,
                market_category="USStock",
                market_type="spot",
                trade_direction="short",
            )


class TestBotTypeRules:
    @pytest.mark.parametrize("bot_type", ["dca", "trend"])
    def test_valid_us_equity_bot(self, bot_type):
        validate_strategy_config(
            exchange_id="ibkr",
            market_category="USStock",
            market_type="spot",
            trade_direction="long",
            bot_type=bot_type,
        )

    @pytest.mark.parametrize("bot_type", ["grid", "martingale"])
    def test_disabled_bot_is_rejected(self, bot_type):
        with pytest.raises(ValueError, match=f"bot_type='{bot_type}' cannot run"):
            validate_strategy_config(
                exchange_id="ibkr",
                market_category="USStock",
                market_type="spot",
                trade_direction="long",
                bot_type=bot_type,
            )

    def test_unknown_bot_type_remains_backward_compatible(self):
        validate_strategy_config(
            exchange_id="ibkr",
            market_category="USStock",
            market_type="spot",
            trade_direction="long",
            bot_type="custom_user_strategy",
        )


class TestToDictSnapshot:
    def test_snapshot_contains_only_us_equity_live_capabilities(self):
        snapshot = to_dict()
        assert set(snapshot) == {
            "broker_markets", "long_only_brokers", "bot_type_markets", "live_market_categories",
        }
        assert snapshot["live_market_categories"] == ["USStock"]
        assert snapshot["broker_markets"]["alpaca"] == {"USStock": ["spot"]}
        assert "binance" not in snapshot["broker_markets"]
        assert snapshot["bot_type_markets"]["grid"] == []
        assert snapshot["bot_type_markets"]["dca"] == ["USStock"]
        assert sorted(snapshot["long_only_brokers"]) == ["alpaca", "ibkr", "tiger", "webull"]

    def test_matrix_internal_consistency(self):
        for broker in LONG_ONLY_BROKERS:
            assert broker in BROKER_MARKETS
        for markets in BOT_TYPE_MARKETS.values():
            assert markets.issubset(LIVE_MARKET_CATEGORIES)


class TestPolicyEndpoint:
    def test_get_broker_market_returns_equity_snapshot(self, client):
        response = client.get("/api/policy/broker-market")
        assert response.status_code == 200
        body = response.get_json()
        assert body["code"] == 1
        assert body["data"]["live_market_categories"] == ["USStock"]
        assert body["data"]["broker_markets"]["alpaca"] == {"USStock": ["spot"]}
