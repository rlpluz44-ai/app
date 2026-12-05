# NeuroTrade AI - Soros unit test (engine.next_amount / settle_trade) with mocked DB + market
import asyncio
import sys
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, "/app/backend")
import engine  # noqa: E402
from broker import BrokerError, BrokerManager  # noqa: E402
from models import DEFAULT_PAIRS, AppConfig, Trade, utcnow  # noqa: E402


def test_default_pairs_include_the_current_eligible_pair():
    assert len(AppConfig().pairs) == 8
    assert DEFAULT_PAIRS == [
        "EURUSD",
        "GBPUSD",
        "USDJPY",
        "AUDUSD",
        "USDCAD",
        "USDCHF",
        "EURJPY",
        "EURGBP",
    ]


def test_default_timeframe_is_1m_for_fast_entries():
    assert AppConfig().timeframe == "1m"


def test_default_expiry_is_1m_for_fast_entries():
    assert AppConfig().expiry_minutes == 1


def test_agon_entry_policy_uses_the_original_one_minute_retracement_strategy():
    assert engine.NEURAL_ENTRY_TIMEFRAME == "1m"
    assert engine.NEURAL_ENTRY_EXPIRY_MINUTES == 1
    assert engine.agon.ATIVO_AGON == "EURUSD-OTC"
    assert engine.agon.VALOR_AGON == 2


def test_binary_pair_discovery_includes_only_binary_and_turbo_forex_pairs():
    class FakeClient:
        def get_all_open_time(self):
            return {
                "binary": {"EURUSD": {"open": True}, "BTCUSD": {"open": True}},
                "turbo": {"USDJPY": {"open": False}, "EURGBP-OTC": {"open": True}},
                "digital": {"AUDCAD": {"open": True}},
            }

    manager = BrokerManager()
    manager.connected = True
    manager.client = FakeClient()

    pairs = asyncio.run(manager.discover_binary_currency_pairs())

    assert pairs == ["EURGBP-OTC", "EURUSD", "USDJPY"]


def test_buy_rejects_pair_known_to_be_closed_without_sending_order():
    class FakeClient:
        def buy(self, *args):
            raise AssertionError("closed pair must not reach the broker order method")

    manager = BrokerManager()
    manager.connected = True
    manager.client = FakeClient()
    manager.binary_pair_status = {"EURUSD": False}
    manager.binary_pair_status_updated_at = time.monotonic()

    with pytest.raises(BrokerError, match="fechado ou suspenso"):
        asyncio.run(manager.buy("EURUSD", "CALL", 2, 1))


def test_closed_binary_pair_is_not_used_for_agon_entry(monkeypatch):
    class FakeDB:
        class Signals:
            async def insert_one(self, signal):
                raise AssertionError("closed pair must not create a signal")

        signals = Signals()

    cfg = AppConfig(auto_trade=True, schedule_enabled=False, pairs=["EURUSD-OTC"])

    async def get_config():
        return cfg

    async def candles_must_not_be_requested(*args):
        raise AssertionError("closed pair must not be analyzed")

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", candles_must_not_be_requested)
    monkeypatch.setattr(engine.broker_manager, "connected", True)
    monkeypatch.setattr(engine.broker_manager, "binary_pair_status", {"EURUSD-OTC": False})
    monkeypatch.setattr(engine.broker_manager, "binary_pair_status_updated_at", time.monotonic())
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1001)
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine.scan_and_enter(1000))

        assert engine.last_neural_scan["pairs"] == [
            {
                "pair": "EURUSD-OTC",
                "direction": None,
                "confidence": 0.0,
                "decisao": "EURUSD-OTC fechado ou indisponível na IQ Option",
                "indicators": {"estrategia": "retração confirmada de 30–70%"},
            }
        ]
        assert engine.last_neural_scan["opened"] == []
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_record_scan_updates_neural_status():
    previous = engine.last_neural_scan.copy()
    candle_at = datetime(2026, 12, 2, 21, 0, tzinfo=engine.timezone.utc)
    reports = [{"pair": "EURUSD", "direction": None, "confidence": 0.0, "decisao": "sem sinal neural"}]

    try:
        engine.record_neural_scan(candle_at, reports, None, "sem entrada válida")

        assert engine.last_neural_scan["candle_at"] == candle_at.isoformat()
        assert engine.last_neural_scan["at"]
        assert engine.last_neural_scan["pairs"] == reports
        assert engine.last_neural_scan["best"] is None
        assert engine.last_neural_scan["note"] == "sem entrada válida"
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous)


def test_scan_and_enter_runs_original_retracement_and_fixed_entry(monkeypatch):
    class Signals:
        def __init__(self):
            self.inserted = []

        async def insert_one(self, signal):
            self.inserted.append(signal)

        async def update_one(self, *args, **kwargs):
            return None

    class FakeDB:
        signals = Signals()

    cfg = AppConfig(
        auto_trade=True,
        schedule_enabled=False,
        pairs=["EURUSD"],
        stake=20,
        timeframe="5m",
        expiry_minutes=5,
    )
    candles = pd.DataFrame(
        [
            {"Open": 1.0, "High": 1.11, "Low": 0.99, "Close": 1.1},
            {"Open": 1.1, "High": 1.11, "Low": 1.04, "Close": 1.05},
        ]
    )
    executions = []

    async def get_config():
        return cfg

    async def closed_candles(pair, entry_cfg, open_ts):
        assert pair == "EURUSD-OTC"
        assert entry_cfg.timeframe == "1m"
        assert entry_cfg.expiry_minutes == 1
        assert entry_cfg.stake == 2
        return candles

    async def execute(entry_cfg, signal):
        executions.append((entry_cfg, signal))
        return True

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", closed_candles)
    monkeypatch.setattr(engine, "execute_auto_signal", execute)
    monkeypatch.setattr(engine.broker_manager, "connected", True)
    monkeypatch.setattr(engine.broker_manager, "binary_pair_is_open", lambda pair: True)
    monkeypatch.setattr(engine.broker_manager, "suspended_pairs", set())
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1001)
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine.scan_and_enter(1000))

        assert len(FakeDB.signals.inserted) == 1
        signal = FakeDB.signals.inserted[0]
        assert signal["pair"] == "EURUSD-OTC"
        assert signal["direction"] == "CALL"
        assert signal["confidence"] == 0.65
        assert signal["indicators"]["origem"] == "AGON · RETRAÇÃO"
        assert executions[0][0].stake == 2
        assert executions[0][0].daily_profit_target == 100
        assert engine.last_neural_scan["opened"] == ["EURUSD-OTC"]
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_original_retracement_rejects_pullbacks_outside_30_to_70_percent():
    candles = [
        {"open": 1.0, "high": 1.11, "low": 0.99, "close": 1.1},
        {"open": 1.1, "high": 1.11, "low": 1.08, "close": 1.08},
    ]

    assert engine.agon.tem_retracao(candles) is None


def test_legacy_neural_scanner_opens_best_approved_signal(monkeypatch):
    class Signals:
        def __init__(self):
            self.inserted = []

        async def insert_one(self, signal):
            self.inserted.append(signal)

        async def update_one(self, *args, **kwargs):
            return None

    class FakeDB:
        signals = Signals()

    cfg = AppConfig(
        auto_trade=True,
        schedule_enabled=False,
        pairs=["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"],
        timeframe="5m",
        expiry_minutes=5,
        min_confidence=0.61,
        aggressive_mode=True,
    )
    df = pd.DataFrame({"Close": np.arange(60, dtype=float)})
    predictions = {
        "EURUSD": {
            "direction": "CALL",
            "confidence": 0.7,
            "price": 1.0,
            "indicators": {"score_neural": 0.75},
        },
        "GBPUSD": {
            "direction": "PUT",
            "confidence": 0.8,
            "price": 1.2,
            "indicators": {"score_neural": 0.85},
        },
        "USDJPY": {
            "direction": "CALL",
            "confidence": 0.77,
            "price": 150.0,
            "indicators": {"score_neural": 0.8},
        },
        "AUDUSD": {
            "direction": "PUT",
            "confidence": 0.65,
            "price": 0.65,
            "indicators": {"score_neural": 0.9},
        },
        "USDCAD": {
            "direction": "CALL",
            "confidence": 0.99,
            "price": 1.4,
            "indicators": {"score_neural": 0.7},
        },
    }
    calls = []
    executions = []

    async def get_config():
        return cfg

    async def closed_candles(pair, config, open_ts):
        assert config.timeframe == "1m"
        assert config.expiry_minutes == 1
        pair_df = df.copy()
        pair_df.attrs["pair"] = pair
        return pair_df

    async def predict(pair, timeframe, *, df, min_conf, aggressive):
        calls.append((pair, timeframe, min_conf, aggressive))
        return predictions[pair]

    async def execute(config, signal):
        executions.append((config, signal))
        return True

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", closed_candles)
    pattern_directions = {
        "EURUSD": "CALL",
        "GBPUSD": "PUT",
        "USDJPY": "CALL",
        "AUDUSD": "PUT",
        "USDCAD": "CALL",
    }
    monkeypatch.setattr(
        engine.market,
        "candlestick_pattern_signal",
        lambda candles: {
            "direction": pattern_directions[candles.attrs["pair"]],
            "patterns": ["Engulfing"],
        },
    )
    monkeypatch.setattr(
        engine.neural,
        "_load",
        lambda pair, timeframe: {"selective_accuracy": 0.6, "selective_samples": 40},
    )
    monkeypatch.setattr(engine.neural, "predict", predict)
    monkeypatch.setattr(engine, "execute_auto_signal", execute)
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1002)
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine._scan_neural_and_enter(1000))

        expected_calls = [
            ("EURUSD", "1m", 0.61, True),
            ("GBPUSD", "1m", 0.61, True),
            ("USDJPY", "1m", 0.61, True),
            ("AUDUSD", "1m", 0.61, True),
            ("USDCAD", "1m", 0.61, True),
        ]
        assert calls == expected_calls + expected_calls
        assert [signal["pair"] for signal in FakeDB.signals.inserted] == ["AUDUSD"]
        assert all(signal["indicators"]["origem"] == "SISTEMA NEURAL" for signal in FakeDB.signals.inserted)
        assert all(signal["expires_at"] == signal["candle_at"] + timedelta(seconds=12) for signal in FakeDB.signals.inserted)
        assert [signal["indicators"]["padrões_candlestick"] for signal in FakeDB.signals.inserted] == [
            ["Engulfing"]
        ]
        assert all("agentes" not in signal["indicators"] for signal in FakeDB.signals.inserted)
        assert all(config.timeframe == "1m" and config.expiry_minutes == 1 for config, _ in executions)
        assert [signal["pair"] for _, signal in executions] == ["AUDUSD"]
        assert engine.last_neural_scan["best"] == "AUDUSD"
        assert engine.last_neural_scan["opened"] == ["AUDUSD"]
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_scan_reports_neural_validation_block(monkeypatch):
    class Signals:
        async def insert_one(self, signal):
            raise AssertionError("an unvalidated signal must not be inserted")

    class FakeDB:
        signals = Signals()

    cfg = AppConfig(auto_trade=True, schedule_enabled=False, pairs=["EURUSD"])
    df = pd.DataFrame({"Close": np.arange(60, dtype=float)})

    async def get_config():
        return cfg

    async def closed_candles(pair, config, open_ts):
        return df

    monkeypatch.setattr(
        engine.market,
        "candlestick_pattern_signal",
        lambda _: {"direction": "CALL", "patterns": ["Hammer"]},
    )
    async def predict(*args, **kwargs):
        raise AssertionError("an unvalidated model must not be asked to generate an order")

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", closed_candles)
    monkeypatch.setattr(engine.neural, "_load", lambda pair, timeframe: {
        "selective_accuracy": 0.52,
        "selective_samples": 51,
    })
    monkeypatch.setattr(engine.neural, "predict", predict)
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1002)
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine._scan_neural_and_enter(1000))

        assert "52.0%" in engine.last_neural_scan["pairs"][0]["decisao"]
        assert "51 amostras" in engine.last_neural_scan["pairs"][0]["decisao"]
        assert "mínimo 56%" in engine.last_neural_scan["pairs"][0]["decisao"]
        assert engine.last_neural_scan["opened"] == []
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_scan_waits_for_confirmed_candlestick_pattern(monkeypatch):
    class Signals:
        async def insert_one(self, signal):
            raise AssertionError("no pattern should not create a signal")

    class FakeDB:
        signals = Signals()

    async def get_config():
        return AppConfig(auto_trade=True, schedule_enabled=False, pairs=["EURUSD"])

    async def closed_candles(pair, config, open_ts):
        return pd.DataFrame({"Close": np.arange(60, dtype=float)})

    def model_should_not_load(*args):
        raise AssertionError("pattern filter must run before model prediction")

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", closed_candles)
    monkeypatch.setattr(engine.market, "candlestick_pattern_signal", lambda _: None)
    monkeypatch.setattr(engine.neural, "_load", model_should_not_load)
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1001)
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine._scan_neural_and_enter(1000))

        assert engine.last_neural_scan["pairs"][0]["decisao"] == (
            "aguardando padrão candlestick confirmado na vela de 1m"
        )
        assert engine.last_neural_scan["opened"] == []
    finally:
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_scan_cancels_pre_signal_when_closed_candle_pattern_changes(monkeypatch):
    class Signals:
        async def insert_one(self, signal):
            raise AssertionError("an unconfirmed pre-signal must not create an order")

    class FakeDB:
        signals = Signals()

    pair_df = pd.DataFrame({"Close": np.arange(60, dtype=float)})

    async def get_config():
        return AppConfig(auto_trade=True, schedule_enabled=False, pairs=["EURUSD"])

    async def closed_candles(pair, config, open_ts):
        return pair_df

    async def predict(*args, **kwargs):
        raise AssertionError("direction changed; no neural recheck or order should run")

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "get_config", get_config)
    monkeypatch.setattr(engine, "_closed_candles", closed_candles)
    monkeypatch.setattr(engine.market, "candlestick_pattern_signal", lambda _: {
        "direction": "PUT",
        "patterns": ["Shooting Star"],
    })
    monkeypatch.setattr(engine.neural, "predict", predict)
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 1001)
    engine._prepared_scans[1000] = {
        "note": "pré-análise concluída",
        "reports": [
            {
                "pair": "EURUSD",
                "direction": "CALL",
                "confidence": 0.8,
                "price": 1.0,
                "indicators": {"score_neural": 0.8},
                "decisao": "pré-sinal Engulfing",
            }
        ],
    }
    previous_scan = engine.last_neural_scan.copy()

    try:
        asyncio.run(engine._scan_neural_and_enter(1000))

        assert engine.last_neural_scan["opened"] == []
        assert engine.last_neural_scan["pairs"][0]["direction"] is None
        assert "não confirmado" in engine.last_neural_scan["pairs"][0]["decisao"]
    finally:
        engine._prepared_scans.pop(1000, None)
        engine.last_neural_scan.clear()
        engine.last_neural_scan.update(previous_scan)


def test_auto_signal_records_broker_rejection(monkeypatch):
    class Signals:
        def __init__(self):
            self.update = None

        async def update_one(self, query, update):
            self.update = (query, update)

    class FakeDB:
        signals = Signals()

    async def allow_risk(cfg, amount):
        return True, ""

    async def reject_order(*args, **kwargs):
        raise BrokerError("Ativo indisponível")

    monkeypatch.setattr(engine.dbx, "db", FakeDB())
    monkeypatch.setattr(engine, "risk_ok", allow_risk)
    monkeypatch.setattr(engine, "open_trade", reject_order)

    signal = {"signal_id": "signal-rejected", "pair": "EURUSD", "direction": "CALL"}
    result = asyncio.run(engine.execute_auto_signal(AppConfig(auto_trade=True), signal))

    assert result is False
    assert signal["error"] == "Ativo indisponível"
    assert FakeDB.signals.update == (
        {"signal_id": "signal-rejected"},
        {"$set": {"status": "failed", "error": "Ativo indisponível"}},
    )


def test_broker_candles_paginates_requests_over_1000():
    class FakeClient:
        def __init__(self):
            self.requested_counts = []

        def get_candles(self, pair, size, count, end_time):
            self.requested_counts.append(count)
            last_open = int(end_time // size) * size
            return [
                {
                    "from": last_open - index * size,
                    "open": 1.0,
                    "max": 1.1,
                    "min": 0.9,
                    "close": 1.0,
                }
                for index in range(count)
            ]

    manager = BrokerManager()
    manager.connected = True
    manager.client = FakeClient()

    candles = asyncio.run(manager.candles("EURUSD", count=2100, size=60, include_forming=True))

    assert manager.client.requested_counts == [1000, 1000, 100]
    assert len(candles) == 2100


def test_trade_query_ignores_all_status_and_broker_filters():
    import server

    assert server.trade_query(status="all", broker="all") == {}
    assert server.trade_query(status="open", broker="all") == {"status": "open"}
    assert server.trade_query(status="all", broker="iqoption") == {"broker": "iqoption"}


def test_neural_trade_performance_excludes_legacy_and_pending_trades():
    import server

    trades = [
        {"signal_id": "neural-win", "status": "won"},
        {"signal_id": "neural-loss", "status": "lost"},
        {"signal_id": "neural-draw", "status": "draw"},
        {"signal_id": "legacy-win", "status": "won"},
        {"signal_id": "neural-open", "status": "open"},
    ]
    signals = [
        {"signal_id": "neural-win", "indicators": {"origem": "SISTEMA NEURAL"}},
        {"signal_id": "neural-loss", "indicators": {"origem": "SISTEMA NEURAL"}},
        {"signal_id": "neural-draw", "indicators": {"origem": "SISTEMA NEURAL"}},
        {"signal_id": "legacy-win", "indicators": {"origem": "AGENTES"}},
        {"signal_id": "neural-open", "indicators": {"origem": "SISTEMA NEURAL"}},
    ]

    assert server.neural_trade_performance(trades, signals) == {
        "wins": 1,
        "losses": 1,
        "draws": 1,
        "samples": 3,
        "win_rate": 0.5,
    }


def test_weekend_schedule_requires_connected_otc_and_respects_hours():
    sunday_noon = engine.datetime(2026, 11, 15, 12, 0, tzinfo=engine.BRT)
    cfg = AppConfig(
        schedule_enabled=True,
        schedule=[{"start": "07:00", "end": "23:00"}],
    )

    assert not engine.schedule_ok(cfg, now=sunday_noon)
    assert engine.schedule_ok(cfg, allow_weekend_broker_pairs=True, now=sunday_noon)

    sunday_night = engine.datetime(2026, 11, 15, 23, 30, tzinfo=engine.BRT)
    assert engine.schedule_ok(cfg, allow_weekend_broker_pairs=True, now=sunday_night)

    monday_night = engine.datetime(2026, 11, 16, 23, 30, tzinfo=engine.BRT)
    assert not engine.schedule_ok(cfg, allow_weekend_broker_pairs=True, now=monday_night)


def test_weekend_session_includes_broker_otc_pairs():
    pairs = ["EURUSD", "EURUSD-OTC", "GBPUSD-OTC"]

    assert engine.pairs_for_session(pairs, weekend=True) == pairs
    assert engine.pairs_for_session(pairs, weekend=False) == pairs


def test_session_limits_analysis_to_nine_unique_pairs():
    pairs = [f"PAIR{index}" for index in range(14)]

    selected = engine.pairs_for_session(pairs, weekend=False)

    assert selected == pairs[:9]
    assert engine.pairs_for_session(pairs[:4] + pairs, weekend=False) == pairs[:9]


def test_candle_loop_starts_agon_scan_at_candle_open(monkeypatch):
    async def sleep(delay):
        sleeps.append(delay)

    async def prepare_next_candle(open_ts):
        prepared.append(open_ts)

    async def scan_and_enter(open_ts):
        assert open_ts == 60
        raise asyncio.CancelledError

    sleeps = []
    prepared = []
    monkeypatch.setattr(engine, "candle_size_seconds", lambda timeframe: 60)
    monkeypatch.setattr(engine.broker_manager, "now", lambda: 10)
    monkeypatch.setattr(engine.asyncio, "sleep", sleep)
    monkeypatch.setattr(engine, "prepare_next_candle", prepare_next_candle)
    monkeypatch.setattr(engine, "scan_and_enter", scan_and_enter)
    monkeypatch.setattr(engine, "_last_scanned_open", 0)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(engine.candle_loop())

    assert sleeps == [50]
    assert prepared == []


def test_tick_does_not_execute_pending_signals_outside_agon_scanner(monkeypatch):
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

    assert executed == []


def test_get_config_migrates_legacy_default_pairs(monkeypatch):
    class ConfigCollection:
        def __init__(self):
            self.doc = {
                "_id": "app",
                "pairs": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD"],
                "min_confidence": 0.7,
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
    assert cfg.min_confidence == 0.7
    assert fake_db.config.saved["min_confidence"] == 0.7


class FakeColl:
    async def update_one(self, *a, **k):
        return None


class FakeStateColl:
    def __init__(self):
        self.documents = {}

    async def find_one(self, query):
        return self.documents.get(query["_id"])

    async def update_one(self, query, update, upsert=False):
        self.documents[query["_id"]] = update["$set"]


class FakeDB:
    def __init__(self):
        self.trades = FakeColl()
        self.state = FakeStateColl()


def _trade(amount, direction, soros_level, entry=1.0):
    t = Trade(trade_id="TEST_x", pair="EURUSD", direction=direction, amount=amount, broker="simulated",
              mode="SIMULATED", payout=0.85, entry_price=entry, soros_level=soros_level,
              expires_at=utcnow() - timedelta(minutes=1))
    return t.to_mongo()


def test_soros_cycle(monkeypatch):
    fake_db = FakeDB()
    monkeypatch.setattr(engine.dbx, "db", fake_db)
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
    assert "loss_confirmation" not in fake_db.state.documents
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


def test_broker_connect_enables_automatic_entries(monkeypatch):
    import server

    cfg = AppConfig(auto_trade=False, account_mode="PRACTICE")
    saved = {}
    test_password = "not-a-real-password"

    async def connect(email, password, mode):
        assert email == "trader@example.com"
        assert password == test_password
        assert mode == "PRACTICE"
        return 250.0

    async def get_config():
        return cfg

    async def save_config(updated_cfg):
        saved["config"] = updated_cfg.model_copy(deep=True)
        return updated_cfg

    async def discover_pairs():
        return []

    monkeypatch.setattr(server.broker_manager, "connect", connect)
    monkeypatch.setattr(server.broker_manager, "discover_binary_currency_pairs", discover_pairs)
    monkeypatch.setattr(server.engine, "get_config", get_config)
    monkeypatch.setattr(server.engine, "save_config", save_config)

    result = asyncio.run(
        server.broker_connect(
            server.BrokerConnect(
                email="trader@example.com",
                password=test_password,
                mode="PRACTICE",
            )
        )
    )

    assert result["connected"] is True
    assert result["mode"] == "PRACTICE"
    assert saved["config"].auto_trade is True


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


def test_neural_ensemble_agreement_uses_fitted_estimators():
    class Estimator:
        def __init__(self, probability):
            self.probability = probability

        def predict_proba(self, row):
            return np.array([[1 - self.probability, self.probability]])

    class UnfittedEstimator:
        def predict_proba(self, row):
            raise ValueError("estimator is not fitted")

    class VotingModel:
        estimators = [UnfittedEstimator()]
        estimators_ = [Estimator(0.8), Estimator(0.78), Estimator(0.76)]

    agreement, dispersion = engine.neural.ensemble_agreement(VotingModel(), np.array([[1.0]]))

    assert agreement == 1.0
    assert dispersion < 0.14


def test_aggressive_neural_prediction_accepts_two_of_three_estimators(monkeypatch):
    class Model:
        def predict_proba(self, row):
            return np.array([[0.2, 0.8]])

    bundle = {"model": Model(), "selective_accuracy": 0.6, "threshold": 0.55}
    snapshot = {
        "features": {feature: 0.0 for feature in engine.market.FEATURES},
        "fresh": True,
        "candle_at": utcnow(),
        "price": 1.0,
        "indicators": {},
    }
    monkeypatch.setattr(engine.neural, "_load", lambda pair, timeframe: bundle)
    monkeypatch.setattr(engine.market, "latest_snapshot", lambda df, timeframe: snapshot)
    monkeypatch.setattr(engine.neural, "ensemble_agreement", lambda model, row: (2 / 3, 0.1))
    monkeypatch.setattr(engine.neural, "_confluence", lambda direction, features: (4, False))
    monkeypatch.setattr(engine.neural, "neural_quality_score", lambda *args: 0.9)
    monkeypatch.setattr(
        engine.neural, "regime_min_confidence", lambda features, base, aggressive: ("TENDENCIA", 0.55)
    )
    monkeypatch.setattr(engine.neural, "_higher_tf_trend", lambda df: None)

    prediction = asyncio.run(
        engine.neural.predict("TEST", "1m", df=object(), min_conf=0.5, aggressive=True)
    )

    assert prediction["direction"] == "CALL"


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


def test_tick_does_not_create_neural_entries(monkeypatch):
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

    assert fake_db.signals.inserted == []
    assert executed == []


def test_maybe_autotrain_starts_training_when_model_is_stale(monkeypatch, tmp_path):
    class ModelCursor:
        async def to_list(self, limit):
            return [
                {
                    "key": "EURUSD_1m",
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
    (tmp_path / f"EURUSD_1m_v{engine.neural.MODEL_VERSION}.joblib").touch()

    asyncio.run(engine.maybe_autotrain())

    assert started == [(["EURUSD"], "1m")]
