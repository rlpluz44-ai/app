# NeuroTrade AI - Soros unit test (engine.next_amount / settle_trade) with mocked DB + market
import asyncio
import sys
from datetime import timedelta

sys.path.insert(0, "/app/backend")
import engine  # noqa: E402
from models import AppConfig, Trade, utcnow  # noqa: E402


class FakeColl:
    async def update_one(self, *a, **k):
        return None


class FakeDB:
    trades = FakeColl()


def _trade(amount, direction, soros_level, entry=1.0):
    t = Trade(trade_id="TEST_x", pair="EURUSD", direction=direction, amount=amount, broker="simulated",
              mode="SIMULATED", payout=0.85, entry_price=entry, soros_level=soros_level,
              expires_at=utcnow() - timedelta(minutes=1))
    return t.to_mongo()


def test_soros_cycle(monkeypatch):
    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    price = {"p": 1.1}

    async def fake_candles(pair, tf):
        return None

    monkeypatch.setattr(engine.market, "get_candles", fake_candles)
    monkeypatch.setattr(engine.market, "latest_snapshot", lambda df, tf: {"price": price["p"]})
    engine._soros.clear()
    cfg = AppConfig(stake=10, soros_enabled=True)
    assert engine.next_amount(cfg, "EURUSD") == 10
    # WIN base -> next = stake + profit
    asyncio.run(engine.settle_trade(_trade(10, "CALL", 0), cfg))
    assert engine.next_amount(cfg, "EURUSD") == 18.5
    # WIN at soros level -> reset
    asyncio.run(engine.settle_trade(_trade(18.5, "CALL", 1), cfg))
    assert engine.next_amount(cfg, "EURUSD") == 10
    # WIN base then LOSS -> reset
    asyncio.run(engine.settle_trade(_trade(10, "CALL", 0), cfg))
    assert engine.next_amount(cfg, "EURUSD") == 18.5
    asyncio.run(engine.settle_trade(_trade(18.5, "PUT", 1), cfg))
    assert engine.next_amount(cfg, "EURUSD") == 10
    # disabled -> always base
    cfg.soros_enabled = False
    assert engine.next_amount(cfg, "EURUSD") == 10
