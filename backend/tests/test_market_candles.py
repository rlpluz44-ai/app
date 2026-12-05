import asyncio
import sys

import pandas as pd
import pytest
from fastapi import HTTPException

sys.path.insert(0, "/app/backend")
import server  # noqa: E402


def test_register_binary_currency_pairs_adds_valid_symbols_and_excludes_crypto():
    pair = "USDMXN"
    try:
        registered = server.market.register_binary_currency_pairs(
            [pair, "BTCUSD", "ABC", "EURUSD-DIGITAL"]
        )

        assert registered == [pair]
        assert pair in server.market.BROKER_PAIRS
        assert pair in server.market.VALID_PAIRS
        assert "BTCUSD" not in registered
    finally:
        server.market.clear_binary_currency_pairs()


def test_binary_pair_list_syncs_new_pairs_into_automatic_scan(monkeypatch):
    pair = "USDMXN"
    cfg = server.AppConfig(pairs=["EURUSD"])
    trained = []

    async def discover_pairs():
        return ["EURUSD", pair]

    async def get_config():
        return cfg

    async def save_config(config):
        assert config is cfg

    monkeypatch.setattr(server.broker_manager, "discover_binary_currency_pairs", discover_pairs)
    monkeypatch.setattr(server.engine, "get_config", get_config)
    monkeypatch.setattr(server.engine, "save_config", save_config)
    monkeypatch.setattr(server.engine, "start_training", lambda pairs, timeframe: trained.extend(pairs))

    try:
        result = asyncio.run(server.broker_binary_pairs())

        assert pair in result["pairs"]
        assert pair in cfg.pairs
        assert trained == [pair]
    finally:
        server.market.clear_binary_currency_pairs()


def test_market_candles_returns_limited_ohlc(monkeypatch):
    index = pd.date_range("2026-11-15T12:00:00Z", periods=3, freq="5min")
    frame = pd.DataFrame(
        {
            "Open": [1.1, 1.2, 1.3],
            "High": [1.15, 1.25, 1.35],
            "Low": [1.05, 1.15, 1.25],
            "Close": [1.12, 1.22, 1.32],
        },
        index=index,
    )

    async def fake_get_candles(pair, timeframe):
        assert pair == "EURUSD"
        assert timeframe == "5m"
        return frame

    monkeypatch.setattr(server.market, "get_live_candles", fake_get_candles)

    result = asyncio.run(server.market_candles("EURUSD", "5m", 2))

    assert len(result) == 2
    assert result[0]["time"] == index[1].isoformat()
    assert result[0]["open"] == 1.2
    assert result[1]["close"] == 1.32


def test_download_keeps_forming_candle_only_for_live_monitor(monkeypatch):
    index = pd.date_range("2026-11-15T12:00:00Z", periods=3, freq="5min")
    frame = pd.DataFrame(
        {"Open": [1.1, 1.2, 1.3], "High": [1.15, 1.25, 1.35], "Low": [1.05, 1.15, 1.25], "Close": [1.12, 1.22, 1.32]},
        index=index,
    )
    monkeypatch.setattr(server.market.yf, "download", lambda *args, **kwargs: frame)

    completed = server.market._download("EURUSD", "5m", "30d")
    live = server.market._download("EURUSD", "5m", "30d", include_forming=True)

    assert len(completed) == 2
    assert len(live) == 3


def test_otc_monitor_requests_forming_candles(monkeypatch):
    index = pd.date_range("2026-11-15T12:00:00Z", periods=2, freq="1min")
    frame = pd.DataFrame(
        {"Open": [1.1, 1.2], "High": [1.15, 1.25], "Low": [1.05, 1.15], "Close": [1.12, 1.22]},
        index=index,
    )

    async def fake_broker_candles(pair, count, size, include_forming):
        assert pair == "EURUSD-OTC"
        assert count >= 60
        assert size == 60
        assert include_forming is True
        return frame

    monkeypatch.setattr(server.broker_manager, "candles", fake_broker_candles)

    result = asyncio.run(server.market_candles("EURUSD-OTC", "1m", 10))

    assert len(result) == 2
    assert result[-1]["close"] == 1.22


def test_otc_monitor_uses_broker_candles(monkeypatch):
    index = pd.date_range("2026-11-15T12:00:00Z", periods=2, freq="1min")
    frame = pd.DataFrame(
        {"Open": [60000, 60100], "High": [60100, 60200], "Low": [59900, 60000], "Close": [60050, 60150]},
        index=index,
    )

    async def fake_broker_candles(pair, count, size, include_forming):
        assert pair == "EURUSD-OTC"
        assert count >= 60
        assert size == 60
        assert include_forming is True
        return frame

    monkeypatch.setattr(server.broker_manager, "candles", fake_broker_candles)

    result = asyncio.run(server.market_candles("EURUSD-OTC", "1m", 10))

    assert len(result) == 2
    assert result[-1]["close"] == 60150


def test_market_candles_rejects_unknown_timeframe():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.market_candles("EURUSD", "2m", 48))

    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    ("opens", "highs", "lows", "closes", "direction", "pattern"),
    [
        (
            [10, 10, 10, 10, 7.8],
            [10.5, 10.5, 10.5, 10.5, 10.5],
            [9.5, 9.5, 9.5, 7.5, 7.5],
            [10, 10, 10, 8, 10.2],
            "CALL",
            "Bullish Engulfing",
        ),
        (
            [10, 10, 10, 10, 12.2],
            [10.5, 10.5, 10.5, 12.5, 12.5],
            [9.5, 9.5, 9.5, 9.5, 9.5],
            [10, 10, 10, 12, 9.8],
            "PUT",
            "Bearish Engulfing",
        ),
    ],
)
def test_candlestick_pattern_signal_detects_engulfing_direction(
    opens, highs, lows, closes, direction, pattern
):
    frame = pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes},
        index=pd.date_range("2026-11-15T12:00:00Z", periods=5, freq="1min"),
    )

    result = server.market.candlestick_pattern_signal(frame)

    assert result is not None
    assert result["direction"] == direction
    assert pattern in result["patterns"]


@pytest.mark.parametrize(
    ("opens", "highs", "lows", "closes", "direction", "pattern"),
    [
        (
            [13, 12, 11, 10, 9.5],
            [13.5, 12.5, 11.5, 10.5, 9.5],
            [11.5, 10.5, 9.5, 8.5, 7.8],
            [12, 11, 10, 9, 9.2],
            "CALL",
            "Hammer",
        ),
        (
            [9, 10, 11, 12, 12.5],
            [10.5, 11.5, 12.5, 13.5, 14.2],
            [8.5, 9.5, 10.5, 11.5, 12.5],
            [10, 11, 12, 13, 12.8],
            "PUT",
            "Shooting Star",
        ),
    ],
)
def test_candlestick_pattern_signal_uses_trend_for_wick_reversals(
    opens, highs, lows, closes, direction, pattern
):
    frame = pd.DataFrame(
        {"Open": opens, "High": highs, "Low": lows, "Close": closes},
        index=pd.date_range("2026-11-15T12:00:00Z", periods=5, freq="1min"),
    )

    result = server.market.candlestick_pattern_signal(frame)

    assert result is not None
    assert result["direction"] == direction
    assert pattern in result["patterns"]


@pytest.mark.parametrize(
    ("direction", "start", "drift", "pullback", "last_move", "expected"),
    [
        ("buy", 1.0, 0.001, -0.0003, 0.03, "CALL"),
        ("sell", 2.0, -0.001, 0.0003, -0.03, "PUT"),
    ],
)
def test_pano_seta_signal_matches_buy_and_sell_rules(
    direction, start, drift, pullback, last_move, expected
):
    close = [start + drift * i for i in range(500)]
    close.extend(close[-1] + pullback * i for i in range(1, 9))
    close.append(close[-1] + last_move)
    series = pd.Series(close)
    open_price = series.shift(1).fillna(series.iloc[0])
    frame = pd.DataFrame(
        {
            "Open": open_price,
            "High": pd.concat([open_price, series], axis=1).max(axis=1) + 0.001,
            "Low": pd.concat([open_price, series], axis=1).min(axis=1) - 0.001,
            "Close": series,
        },
        index=pd.date_range("2026-11-15T12:00:00Z", periods=len(series), freq="1min"),
    )

    signal = server.market.pano_seta_signal(frame)

    assert direction in {"buy", "sell"}
    assert signal["direction"] == expected
    assert signal["indicators"]["origem"] == "SCRIPT PANO+SETA ROXA"


def test_star_million_signal_matches_buy_and_sell_rules():
    index = pd.date_range("2026-11-15T12:00:00Z", periods=120, freq="1min")

    close_buy = [100.0] * 120
    open_buy = [100.0] * 120
    close_buy[-2] = 99.0
    close_buy[-1] = 101.0
    open_buy[-2] = 99.0
    open_buy[-1] = 99.0
    buy_frame = pd.DataFrame(
        {
            "Open": open_buy,
            "High": [value + 0.1 for value in close_buy],
            "Low": [value - 0.1 for value in close_buy],
            "Close": close_buy,
        },
        index=index,
    )

    close_sell = [100.0] * 120
    open_sell = [100.0] * 120
    close_sell[-2] = 101.0
    close_sell[-1] = 99.0
    open_sell[-2] = 101.0
    open_sell[-1] = 101.0
    sell_frame = pd.DataFrame(
        {
            "Open": open_sell,
            "High": [value + 0.1 for value in close_sell],
            "Low": [value - 0.1 for value in close_sell],
            "Close": close_sell,
        },
        index=index,
    )

    buy = server.market.star_million_signal(buy_frame)
    sell = server.market.star_million_signal(sell_frame)

    assert buy is not None
    assert buy["direction"] == "CALL"
    assert buy["indicators"]["origem"] == "STAR MILLION 1.0"
    assert sell is not None
    assert sell["direction"] == "PUT"
    assert sell["indicators"]["origem"] == "STAR MILLION 1.0"
