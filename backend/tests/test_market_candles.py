import asyncio
import sys

import pandas as pd
import pytest
from fastapi import HTTPException

sys.path.insert(0, "/app/backend")
import server  # noqa: E402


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


def test_market_candles_rejects_unknown_timeframe():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(server.market_candles("EURUSD", "2m", 48))

    assert exc.value.status_code == 400


def test_red_candle_put_signal_only_accepts_closed_bearish_candle():
    index = pd.date_range("2026-11-15T12:00:00Z", periods=3, freq="5min")
    frame = pd.DataFrame(
        {
            "Open": [1.100, 1.090, 1.080],
            "High": [1.105, 1.095, 1.085],
            "Low": [1.095, 1.075, 1.065],
            "Close": [1.102, 1.080, 1.070],
        },
        index=index,
    )

    signal = server.market.red_candle_put_signal(frame)

    assert signal is not None
    assert signal["direction"] == "PUT"
    assert signal["indicators"]["origem"] == "VELA VERMELHA"

    green = frame.copy()
    green.loc[green.index[-1], "Close"] = 1.083
    assert server.market.red_candle_put_signal(green) is None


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
