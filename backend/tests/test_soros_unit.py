# NeuroTrade AI - Soros unit test (engine.next_amount / settle_trade) with mocked DB + market
import asyncio
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, "/app/backend")
import engine  # noqa: E402
from broker import BrokerError  # noqa: E402
from models import DEFAULT_PAIRS, AppConfig, Trade, utcnow  # noqa: E402


def test_default_pairs_include_the_current_eligible_pair():
    assert "USDCAD" in AppConfig().pairs
    assert "USDCAD" in DEFAULT_PAIRS


def test_default_timeframe_is_1m_for_fast_entries():
    assert AppConfig().timeframe == "1m"


def test_default_expiry_is_1m_for_fast_entries():
    assert AppConfig().expiry_minutes == 1


def test_trade_query_ignores_all_status_and_broker_filters():
    import server

    assert server.trade_query(status="all", broker="all") == {}
    assert server.trade_query(status="open", broker="all") == {"status": "open"}
    assert server.trade_query(status="all", broker="iqoption") == {"broker": "iqoption"}


def test_weekend_schedule_requires_connected_otc_and_respects_hours():
    sunday_noon = engine.datetime(2026, 11, 15, 12, 0, tzinfo=engine.BRT)
    cfg = AppConfig(
        schedule_enabled=True,
        schedule=[{"start": "07:00", "end": "23:00"}],
    )

    assert not engine.schedule_ok(cfg, now=sunday_noon)
    assert engine.schedule_ok(cfg, allow_weekend_otc=True, now=sunday_noon)

    sunday_night = engine.datetime(2026, 11, 15, 23, 30, tzinfo=engine.BRT)
    assert engine.schedule_ok(cfg, allow_weekend_otc=True, now=sunday_night)

    monday_night = engine.datetime(2026, 11, 16, 23, 30, tzinfo=engine.BRT)
    assert not engine.schedule_ok(cfg, allow_weekend_otc=True, now=monday_night)


def test_weekend_session_only_includes_otc_pairs():
    pairs = ["EURUSD", "EURUSD-OTC", "GBPUSD-OTC"]

    assert engine.pairs_for_session(pairs, weekend=True) == ["EURUSD-OTC", "GBPUSD-OTC"]
    assert engine.pairs_for_session(pairs, weekend=False) == pairs


def test_tick_weekend_executes_only_pending_otc_signals(monkeypatch):
    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        async def to_list(self, limit):
            return self.rows[:limit]

    class Trades:
        def find(self, *args, **kwargs):
            return Cursor([])

    class Signals:
        async def update_many(self, *args, **kwargs):
            return None

        def find(self, *args, **kwargs):
            return Cursor([
                {"pair": "EURUSD", "confidence": 0.99},
                {"pair": "EURUSD-OTC", "confidence": 0.70},
            ])

    class FakeDB:
        trades = Trades()
        signals = Signals()

    cfg = AppConfig(
        auto_trade=True,
        schedule_enabled=True,
        schedule=[{"start": "07:00", "end": "23:00"}],
        pairs=["EURUSD", "EURUSD-OTC"],
    )
    executed = []

    async def get_config():
        return cfg

    async def execute(cfg, signal):
        executed.append(signal)
        return True

    class SundayNightClock:
        @staticmethod
        def now(tz=None):
            return datetime(2026, 11, 15, 23, 30, tzinfo=tz)

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "execute_auto_signal", execute)
    monkeypatch.setattr(engine, "datetime", SundayNightClock)
    monkeypatch.setattr(engine.broker_manager, "connected", True)

    asyncio.run(engine.tick())

    assert [signal["pair"] for signal in executed] == ["EURUSD-OTC"]


def test_get_config_migrates_legacy_default_pairs(monkeypatch):
    class ConfigCollection:
        def __init__(self):
            self.doc = {
                "_id": "app",
                "pairs": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD"],
            }
            self.saved = None

        async def find_one(self, query):
            return self.doc

        async def update_one(self, query, update, upsert=False):
            self.saved = update["$set"]

    class ConfigDB:
        def __init__(self):
            self.config = ConfigCollection()

    fake_db = ConfigDB()
    monkeypatch.setattr(engine.dbx, "db", fake_db)

    cfg = asyncio.run(engine.get_config())

    assert cfg.pairs == DEFAULT_PAIRS
    assert fake_db.config.saved["pairs"] == DEFAULT_PAIRS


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


def test_risk_allows_entries_until_daily_profit_target(monkeypatch):
    class OpenTrades:
        async def count_documents(self, query):
            return 100

    class RiskDB:
        trades = OpenTrades()

    monkeypatch.setattr(engine.dbx, "db", RiskDB())

    async def no_profit_yet():
        return 0

    monkeypatch.setattr(engine, "settled_today_pl", no_profit_yet)

    async def enough_balance():
        return 200

    monkeypatch.setattr(engine.broker_manager, "connected", True)
    monkeypatch.setattr(engine.broker_manager, "balance", enough_balance)

    cfg = AppConfig(bankroll=200, stake=5, daily_profit_target=20)
    assert asyncio.run(engine.risk_ok(cfg)) == (True, "")

    async def target_reached():
        return 20

    monkeypatch.setattr(engine, "settled_today_pl", target_reached)
    assert asyncio.run(engine.risk_ok(cfg)) == (False, "meta de lucro diário atingida")


def test_auto_signal_executes_and_updates_signal(monkeypatch):
    class SignalCollection:
        def __init__(self):
            self.update = None

        async def update_one(self, query, update):
            self.update = (query, update)

    class AutoDB:
        signals = SignalCollection()

    async def allow_risk(cfg, amount):
        return True, ""

    async def open_trade(cfg, pair, direction, signal_id, amount):
        return type(
            "OpenedTrade",
            (),
            {"trade_id": "trade-1", "broker": "iqoption", "mode": "PRACTICE", "order_id": "order-1"},
        )()

    monkeypatch.setattr(engine.dbx, "db", AutoDB())
    monkeypatch.setattr(engine, "risk_ok", allow_risk)
    monkeypatch.setattr(engine, "open_trade", open_trade)

    signal = {"signal_id": "signal-1", "pair": "EURUSD", "direction": "CALL"}
    result = asyncio.run(engine.execute_auto_signal(AppConfig(), signal))

    assert result is True
    assert AutoDB.signals.update == (
        {"signal_id": "signal-1"},
        {
            "$set": {
                "status": "executed",
                "trade_id": "trade-1",
                "broker": "iqoption",
                "mode": "PRACTICE",
                "order_id": "order-1",
            }
        },
    )


def test_regular_unavailable_pair_falls_back_to_otc(monkeypatch):
    class FakeTrades:
        async def insert_one(self, trade):
            return None

    class FakeDB:
        trades = FakeTrades()

    calls = []

    async def fake_buy(pair, direction, amount, expiry):
        calls.append((pair, direction, amount, expiry))
        if pair == "EURJPY":
            raise BrokerError("Ativo EURJPY indisponível no momento pela corretora")
        if pair == "EURJPY-OTC":
            return "OTC-123"
        raise AssertionError(pair)

    async def fake_refresh(pairs):
        return set(pairs)

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine.broker_manager, "connected", True)
    monkeypatch.setattr(engine.broker_manager, "suspended_pairs", set())
    monkeypatch.setattr(engine.broker_manager, "buy", fake_buy)
    monkeypatch.setattr(engine.broker_manager, "refresh_available_pairs", fake_refresh)

    trade = asyncio.run(engine.open_trade(AppConfig(stake=2), "EURJPY", "CALL"))

    assert calls == [("EURJPY", "CALL", 2.0, 1), ("EURJPY-OTC", "CALL", 2.0, 1)]
    assert trade.pair == "EURJPY-OTC"
    assert trade.order_id == "OTC-123"


def test_configured_broker_disconnect_does_not_open_simulated_trade(monkeypatch):
    monkeypatch.setattr(engine.broker_manager, "connected", False)

    async def unexpected_candle_fetch(pair, timeframe):
        raise AssertionError("não deve abrir entrada simulada")

    monkeypatch.setattr(engine.market, "get_candles", unexpected_candle_fetch)
    cfg = AppConfig(broker_email="configured@example.com")

    with pytest.raises(BrokerError, match="IQ Option desconectada"):
        asyncio.run(engine.open_trade(cfg, "EURUSD", "CALL"))


def test_configured_broker_disconnect_does_not_apply_simulated_balance(monkeypatch):
    monkeypatch.setattr(engine.broker_manager, "connected", False)

    async def no_daily_profit():
        return 0

    async def simulated_balance_must_not_be_checked(cfg):
        raise AssertionError("não deve usar a banca simulada da corretora configurada")

    monkeypatch.setattr(engine, "settled_today_pl", no_daily_profit)
    monkeypatch.setattr(engine, "simulated_balance", simulated_balance_must_not_be_checked)
    cfg = AppConfig(bankroll=100, stake=5, broker_email="configured@example.com")

    assert asyncio.run(engine.risk_ok(cfg)) == (
        False,
        "IQ Option desconectada; ordens simuladas estão desativadas",
    )


def test_risk_blocks_entry_above_live_broker_balance(monkeypatch):
    async def no_daily_profit():
        return 0

    async def live_balance():
        return 9.99

    monkeypatch.setattr(engine, "settled_today_pl", no_daily_profit)
    monkeypatch.setattr(engine.broker_manager, "connected", True)
    monkeypatch.setattr(engine.broker_manager, "balance", live_balance)
    cfg = AppConfig(bankroll=100, stake=10)

    assert asyncio.run(engine.risk_ok(cfg)) == (False, "saldo insuficiente na corretora")


def test_best_signal_selects_highest_confidence():
    signals = [
        {"pair": "EURUSD", "confidence": 0.72},
        {"pair": "USDCAD", "confidence": 0.81},
        {"pair": "GBPUSD", "confidence": 0.76},
    ]

    assert engine.best_signal(signals) == signals[1]


def test_best_signal_prioritizes_latest_candle():
    older_candle = utcnow() - timedelta(minutes=5)
    latest_candle = utcnow()
    signals = [
        {"pair": "USDCAD", "confidence": 0.94, "candle_at": older_candle},
        {"pair": "EURUSD", "confidence": 0.72, "candle_at": latest_candle},
        {"pair": "GBPUSD", "confidence": 0.81, "candle_at": latest_candle},
    ]

    assert engine.best_signal(signals) == signals[2]


def test_candle_size_matches_selected_timeframe():
    assert engine.candle_size_seconds("1m") == 60
    assert engine.candle_size_seconds("5m") == 300
    assert engine.candle_size_seconds("15m") == 900


def test_macd_must_confirm_live_signal_direction():
    call_features = {
        "ema9_diff": 0.1,
        "macd_hist": 0.1,
        "rsi": 60,
        "stoch_k": 50,
        "adx": 25,
        "body_ratio": 0.5,
    }
    put_features = {
        "ema9_diff": -0.1,
        "macd_hist": -0.1,
        "rsi": 40,
        "stoch_k": 50,
        "adx": 25,
        "body_ratio": -0.5,
    }

    assert engine.neural._confluence("CALL", call_features) == (4, False)
    assert engine.neural._confluence("PUT", put_features) == (4, False)
    call_features["macd_hist"] = -0.1
    put_features["macd_hist"] = 0.1
    assert engine.neural._confluence("CALL", call_features)[1] is True
    assert engine.neural._confluence("PUT", put_features)[1] is True


def test_candle_body_must_confirm_live_signal_direction():
    features = {
        "ema9_diff": 0.1,
        "macd_hist": 0.1,
        "rsi": 60,
        "stoch_k": 50,
        "adx": 25,
        "body_ratio": -0.2,
    }

    votes, blocked = engine.neural._confluence("CALL", features)

    assert votes == 3
    assert blocked is True


def test_aggressive_mode_is_opt_in_and_relaxes_only_vote_count():
    assert AppConfig().aggressive_mode is False
    assert engine.neural.required_confluence_votes() == 3
    assert engine.neural.required_confluence_votes(aggressive=True) == 2


def test_neural_quality_score_rejects_weak_low_quality_signal():
    weak = {
        "ema9_diff": 0.01,
        "macd_hist": 0.01,
        "rsi": 52,
        "stoch_k": 60,
        "adx": 12,
        "body_ratio": 0.05,
        "atr_norm": 0.003,
    }
    strong = {
        "ema9_diff": 0.08,
        "macd_hist": 0.12,
        "rsi": 62,
        "stoch_k": 72,
        "adx": 30,
        "body_ratio": 0.42,
        "atr_norm": 0.02,
    }

    assert engine.neural.neural_quality_score("CALL", weak, 0.58, 2) < 0.62
    assert engine.neural.neural_quality_score("CALL", strong, 0.85, 4) > 0.8


def test_neural_regime_raises_threshold_in_risky_market():
    trend = {"adx": 30, "ema50_diff": 0.002, "bb_pos": 0.8, "atr_norm": 0.001, "rsi_slope": 2}
    range_market = {"adx": 12, "ema50_diff": 0.0002, "bb_pos": 0.5, "atr_norm": 0.001, "rsi_slope": 1}
    volatile = {"adx": 20, "ema50_diff": 0.0005, "bb_pos": 0.97, "atr_norm": 0.005, "rsi_slope": 12}

    trend_regime, trend_threshold = engine.neural.regime_min_confidence(trend, 0.70)
    range_regime, range_threshold = engine.neural.regime_min_confidence(range_market, 0.70)
    volatile_regime, volatile_threshold = engine.neural.regime_min_confidence(volatile, 0.70)

    assert trend_regime == "TENDENCIA"
    assert range_regime == "FAIXA"
    assert volatile_regime == "VOLATIL"
    assert range_threshold > trend_threshold
    assert volatile_threshold > range_threshold


def test_neural_ensemble_agreement_rejects_model_divergence():
    class Estimator:
        def __init__(self, probability):
            self.probability = probability

        def predict_proba(self, row):
            return np.array([[1 - self.probability, self.probability]])

    class Model:
        estimators = [Estimator(0.80), Estimator(0.78), Estimator(0.76)]

    agreement, dispersion = engine.neural.ensemble_agreement(Model(), np.array([[1.0]]))

    assert agreement == 1.0
    assert dispersion < 0.14


def test_macd_must_confirm_training_calibration_signal():
    features = pd.DataFrame(
        {
            "ema9_diff": [0.1, 0.1, 0.1],
            "macd_hist": [0.1, -0.1, 0.1],
            "rsi": [60, 60, 60],
            "stoch_k": [50, 50, 50],
            "adx": [25, 25, 25],
            "body_ratio": [0.4, 0.4, -0.4],
        }
    )

    mask = engine.neural._filter_mask(features, np.array([0.8, 0.8, 0.8]))
    assert mask.tolist() == [True, False, False]


def test_tick_records_and_executes_only_best_candidate(monkeypatch):
    class EmptyCursor:
        async def to_list(self, limit):
            return []

    class Trades:
        def find(self, *args, **kwargs):
            return EmptyCursor()

    class Signals:
        def __init__(self):
            self.inserted = []

        async def update_many(self, *args, **kwargs):
            return None

        def find(self, *args, **kwargs):
            return EmptyCursor()

        async def count_documents(self, query):
            return 0

        async def insert_one(self, signal):
            self.inserted.append(signal)

    class FakeDB:
        def __init__(self):
            self.trades = Trades()
            self.signals = Signals()

    fake_db = FakeDB()
    cfg = AppConfig(auto_trade=True, schedule_enabled=False, pairs=["EURUSD", "GBPUSD", "USDCAD"])
    confidences = {"EURUSD": 0.72, "GBPUSD": 0.81, "USDCAD": 0.76}
    candle_at = utcnow()
    executed = []

    async def get_config():
        return cfg

    async def predict(pair, timeframe, df=None, min_conf=None, aggressive=False):
        return {
            "direction": "CALL",
            "confidence": confidences[pair],
            "price": 1.0,
            "indicators": {},
                "candle_at": candle_at,
        }

    async def execute(cfg, signal):
        executed.append(signal)
        return True

    monkeypatch.setattr(engine.dbx, "db", fake_db)
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine.neural, "predict", predict)
    monkeypatch.setattr(engine, "execute_auto_signal", execute)
    monkeypatch.setattr(engine.broker_manager, "connected", False)

    class WeekdayClock:
        @staticmethod
        def now(tz=None):
            return datetime(2026, 11, 16, 12, 0, tzinfo=tz)

    monkeypatch.setattr(engine, "datetime", WeekdayClock)

    asyncio.run(engine.tick())

    assert len(fake_db.signals.inserted) == 1
    assert fake_db.signals.inserted[0]["pair"] == "GBPUSD"
    assert len(executed) == 1
    assert executed[0]["pair"] == "GBPUSD"


def test_maybe_autotrain_starts_training_when_model_is_stale(monkeypatch, tmp_path):
    class ModelCursor:
        async def to_list(self, limit):
            return [
                {
                    "key": "EURUSD_5m",
                    "version": engine.neural.MODEL_VERSION,
                    "horizon": engine.horizon_for(cfg),
                    "trained_at": utcnow() - timedelta(days=2),
                }
            ]

    class Models:
        def find(self, query):
            return ModelCursor()

    class AutoTrainDB:
        neural_models = Models()

    cfg = AppConfig(pairs=["EURUSD"], timeframe="5m")
    started = []

    async def get_config():
        return cfg

    def start_training(pairs, timeframe):
        started.append((pairs, timeframe))
        return True

    monkeypatch.setattr(engine.dbx, "db", AutoTrainDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "start_training", start_training)
    monkeypatch.setattr(engine.neural, "MODELS_DIR", tmp_path)
    (tmp_path / f"EURUSD_5m_v{engine.neural.MODEL_VERSION}.joblib").touch()

    asyncio.run(engine.maybe_autotrain())

    assert started == [(["EURUSD"], "5m")]
