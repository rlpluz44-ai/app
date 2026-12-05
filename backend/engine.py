import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import dbx
import agon
import market
import neural
from broker import BrokerError, broker_manager
from models import DEFAULT_PAIRS, AppConfig, NeuralModel, Signal, Trade, utcnow

logger = logging.getLogger(__name__)

TICK_SECONDS = 20
AUTO_TRAIN_CHECK_SECONDS = 3600
AUTO_TRAIN_MAX_AGE = timedelta(hours=24)
TRAINING_CANDLE_COUNT = 5000
BINARY_PAIR_REFRESH_SECONDS = 30
NEURAL_ENTRY_TIMEFRAME = "1m"
NEURAL_ENTRY_EXPIRY_MINUTES = 1
MAX_ANALYZED_PAIRS = 9
BRT = ZoneInfo("America/Sao_Paulo")
_training = {"running": False, "progress": "inativo"}


def schedule_ok(
    cfg: AppConfig, allow_weekend_broker_pairs: bool = False, now: datetime | None = None
) -> bool:
    """Respeita os horários em dias úteis; ativos 24/7 conectados podem operar no fim de semana."""
    if not cfg.schedule_enabled:
        return True
    now = now or datetime.now(BRT)
    if now.weekday() >= 5:  # sábado=5, domingo=6
        return allow_weekend_broker_pairs
    hm = now.strftime("%H:%M")
    return any(str(w.get("start", "")) <= hm < str(w.get("end", "")) for w in (cfg.schedule or []))


async def get_config() -> AppConfig:
    doc = await dbx.db.config.find_one({"_id": "app"})
    if not doc:
        cfg = AppConfig()
        await save_config(cfg)
        return cfg
    cfg = AppConfig.from_mongo(doc)
    legacy_default_schedule = [
        {"start": "09:00", "end": "11:00"},
        {"start": "14:00", "end": "18:00"},
        {"start": "20:00", "end": "22:00"},
    ]
    changed = False
    if cfg.min_confidence == 0.62:
        cfg.min_confidence = 0.65
        changed = True
    if cfg.schedule == legacy_default_schedule:
        cfg.schedule[0]["start"] = "07:00"
        changed = True
    legacy_default_pair_sets = {
        ("EURUSD", "GBPUSD", "USDJPY", "EURJPY"),
        ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"),
        ("EURUSD", "GBPUSD", "USDJPY", "AUDUSD"),
    }
    if tuple(cfg.pairs) in legacy_default_pair_sets:
        cfg.pairs = list(DEFAULT_PAIRS)
        changed = True
    if changed:
        await save_config(cfg)
    return cfg


async def save_config(cfg: AppConfig) -> AppConfig:
    cfg.updated_at = utcnow()
    data = cfg.to_mongo()
    data["_id"] = "app"
    await dbx.db.config.update_one({"_id": "app"}, {"$set": data}, upsert=True)
    return cfg


async def settled_today_pl() -> float:
    # o "dia" vira à meia-noite de Brasília (não UTC)
    start_brt = datetime.now(BRT).replace(hour=0, minute=0, second=0, microsecond=0)
    start = start_brt.astimezone(timezone.utc)
    rows = await dbx.db.trades.aggregate(
        [
            {"$match": {"status": {"$in": ["won", "lost", "draw"]}, "closed_at": {"$gte": start}}},
            {"$group": {"_id": None, "pl": {"$sum": "$profit"}}},
        ]
    ).to_list(1)
    return float(rows[0]["pl"]) if rows else 0.0


async def simulated_balance(cfg: AppConfig) -> float:
    rows = await dbx.db.trades.aggregate(
        [
            {"$match": {"status": {"$in": ["won", "lost", "draw"]}, "broker": "simulated"}},
            {"$group": {"_id": None, "pl": {"$sum": "$profit"}}},
        ]
    ).to_list(1)
    return round(cfg.bankroll + (float(rows[0]["pl"]) if rows else 0.0), 2)


# Soros por par: lucro do último WIN a reinvestir na próxima entrada (1 nível) — memória do servidor
_soros: dict[str, float] = {}
last_neural_scan: dict = {
    "at": None,
    "candle_at": None,
    "pairs": [],
    "best": None,
    "opened": [],
    "note": "aguardando a primeira vela",
}


def record_neural_scan(
    candle_at: datetime,
    reports: list[dict],
    best: dict | None,
    note: str,
    opened_pairs: list[str] | None = None,
) -> None:
    last_neural_scan.update(
        at=candle_at.isoformat(),
        candle_at=candle_at.isoformat(),
        pairs=reports,
        best=best["pair"] if best else None,
        opened=opened_pairs or [],
        note=note,
    )


def horizon_for(cfg: AppConfig) -> int:
    """Velas à frente que a IA prevê = duração da expiração no tempo gráfico."""
    tf_min = market.TF_MINUTES.get(cfg.timeframe, 5)
    return max(1, round(cfg.expiry_minutes / tf_min))


def candle_size_seconds(timeframe: str) -> int:
    return market.TF_MINUTES.get(timeframe, 5) * 60


def pairs_for_session(pairs: list[str], weekend: bool) -> list[str]:
    """Limita a análise a nove pares únicos por vela para caber na janela de entrada."""
    del weekend
    return list(dict.fromkeys(pairs))[:MAX_ANALYZED_PAIRS]


def next_amount(cfg: AppConfig, pair: str) -> float:
    if cfg.soros_enabled:
        return round(cfg.stake + _soros.get(pair, 0.0), 2)
    return cfg.stake


def best_signal(signals: list[dict]) -> dict | None:
    """Seleciona o melhor sinal, priorizando a vela mais recente e depois a confiança."""
    if not signals:
        return None

    def rank(signal: dict) -> tuple[float, float]:
        candle_at = signal.get("candle_at")
        if isinstance(candle_at, datetime):
            candle_key = candle_at.timestamp()
        elif isinstance(candle_at, str):
            try:
                candle_key = datetime.fromisoformat(candle_at.replace("Z", "+00:00")).timestamp()
            except ValueError:
                candle_key = 0.0
        else:
            candle_key = 0.0
        return candle_key, float(signal.get("confidence", 0.0))

    return max(signals, key=rank)


async def risk_ok(cfg: AppConfig, amount: float | None = None) -> tuple[bool, str]:
    if not broker_manager.connected:
        return False, "IQ Option desconectada; ordens simuladas estão desativadas"
    amt = amount if amount is not None else cfg.stake
    pl = await settled_today_pl()
    if pl <= -abs(cfg.max_daily_loss):
        return False, "perda máxima diária atingida"
    if cfg.daily_profit_target > 0 and pl >= cfg.daily_profit_target:
        return False, "meta de lucro diário atingida"
    if amt <= 0 or amt > cfg.bankroll:
        return False, "valor de entrada inválido para a banca"
    try:
        broker_balance = await broker_manager.balance()
    except Exception as exc:
        logger.warning("saldo da corretora indisponível; entrada bloqueada: %s", exc)
        return False, "não foi possível confirmar o saldo da corretora"
    if amt > broker_balance:
        return False, "saldo insuficiente na corretora"
    return True, ""


async def open_trade(
    cfg: AppConfig, pair: str, direction: str, signal_id: str | None = None, amount: float | None = None
) -> Trade:
    amt = amount if amount is not None else cfg.stake
    if not broker_manager.connected:
        raise BrokerError("IQ Option desconectada; ordens simuladas estão desativadas")
    try:
        order_id = await broker_manager.buy(pair, direction, amt, cfg.expiry_minutes)
        traded_pair = pair
    except BrokerError as exc:
        fallback_pair = f"{pair}-OTC" if not pair.endswith("-OTC") else None
        raw = str(exc).lower()
        unavailable = any(
            marker in raw
            for marker in ("indisponível", "unavailable", "suspenso", "suspended", "not available")
        )
        if not unavailable or fallback_pair is None:
            raise
        available = await broker_manager.refresh_available_pairs([fallback_pair])
        if fallback_pair not in available:
            raise
        order_id = await broker_manager.buy(fallback_pair, direction, amt, cfg.expiry_minutes)
        traded_pair = fallback_pair
        logger.info("entrada %s redirecionada para ativo aberto %s", pair, fallback_pair)
    broker_name, mode, entry_price = "iqoption", cfg.account_mode, None

    trade = Trade(
        trade_id=str(uuid.uuid4()),
        signal_id=signal_id,
        pair=traded_pair,
        direction=direction,
        amount=amt,
        broker=broker_name,
        mode=mode,
        payout=cfg.payout,
        entry_price=entry_price,
        order_id=order_id,
        # só é entrada Soros quando o valor inclui o lucro reinvestido (manuais usam o valor base)
        soros_level=1 if (cfg.soros_enabled and _soros.get(pair, 0.0) > 0 and amt > cfg.stake + 1e-9) else 0,
        expires_at=utcnow() + timedelta(minutes=cfg.expiry_minutes),
    )
    await dbx.db.trades.insert_one(trade.to_mongo())
    logger.info(
        "entrada aberta %s %s %s R$%.2f (%s%s)",
        pair, direction, trade.trade_id[:8], amt, broker_name,
        " · soros" if trade.soros_level else "",
    )
    return trade


async def execute_auto_signal(cfg: AppConfig, signal: dict) -> bool:
    if not cfg.auto_trade:
        reason = "execução automática desligada"
        await dbx.db.signals.update_one(
            {"signal_id": signal["signal_id"]},
            {"$set": {"status": "no_trade", "error": reason}},
        )
        signal["error"] = reason
        return False
    amount = next_amount(cfg, signal["pair"])
    ok, reason = await risk_ok(cfg, amount)
    if not ok:
        await dbx.db.signals.update_one(
            {"signal_id": signal["signal_id"]},
            {"$set": {"status": "no_trade", "error": reason}},
        )
        signal["error"] = reason
        logger.info("entrada automática bloqueada %s: %s", signal["pair"], reason)
        return False
    try:
        trade = await open_trade(
            cfg, signal["pair"], signal["direction"], signal_id=signal["signal_id"], amount=amount
        )
    except (BrokerError, RuntimeError) as exc:
        await dbx.db.signals.update_one(
            {"signal_id": signal["signal_id"]},
            {"$set": {"status": "failed", "error": str(exc)}},
        )
        signal["error"] = str(exc)
        logger.warning("auto-execução falhou %s: %s", signal["pair"], exc)
        return False
    await dbx.db.signals.update_one(
        {"signal_id": signal["signal_id"]},
        {
            "$set": {
                "status": "executed",
                "trade_id": trade.trade_id,
                "broker": trade.broker,
                "mode": trade.mode,
                "order_id": trade.order_id,
            }
        },
    )
    return True


async def settle_trade(trade_doc: dict, cfg: AppConfig):
    trade = Trade.from_mongo(trade_doc)
    if trade is None:
        return
    if trade.broker == "iqoption" and not broker_manager.connected:
        # sem conexão não dá para consultar o resultado; após 10 min libera a vaga
        # para não travar as próximas entradas — resultado deve ser conferido na corretora
        exp = trade.expires_at if trade.expires_at.tzinfo else trade.expires_at.replace(tzinfo=timezone.utc)
        if utcnow() > exp + timedelta(minutes=10):
            await dbx.db.trades.update_one(
                {"trade_id": trade.trade_id},
                {"$set": {"status": "error", "closed_at": utcnow()}},
            )
            logger.warning("entrada %s sem resultado (corretora desconectada) — conferir na IQ Option", trade.trade_id[:8])
        return
    try:
        if trade.broker == "iqoption":
            profit = await broker_manager.result(trade.order_id)
            status = "won" if profit > 0 else ("draw" if profit == 0 else "lost")
            exit_price = None
        else:
            df = await market.get_candles(trade.pair, cfg.timeframe)
            snap = market.latest_snapshot(df, cfg.timeframe)
            if not snap:
                return  # sem preço ainda; tenta no próximo ciclo
            exit_price = snap["price"]
            entry = trade.entry_price or exit_price
            exp = trade.expires_at if trade.expires_at.tzinfo else trade.expires_at.replace(tzinfo=timezone.utc)
            if exit_price == entry and utcnow() < exp + timedelta(minutes=10):
                return  # feed ainda sem vela nova — aguarda em vez de marcar empate falso
            moved_up, moved_down = exit_price > entry, exit_price < entry
            if (trade.direction == "CALL" and moved_up) or (trade.direction == "PUT" and moved_down):
                status, profit = "won", round(trade.amount * trade.payout, 2)
            elif exit_price == entry:
                status, profit = "draw", 0.0
            else:
                status, profit = "lost", -trade.amount

        await dbx.db.trades.update_one(
            {"trade_id": trade.trade_id},
            {"$set": {"status": status, "profit": profit, "exit_price": exit_price, "closed_at": utcnow()}},
        )
        # Soros (1 nível): após WIN de entrada normal, reinveste o lucro na próxima;
        # após WIN do Soros, LOSS ou empate, volta ao valor base
        if cfg.soros_enabled:
            if status == "won" and not trade.soros_level:
                _soros[trade.pair] = float(profit)
            else:
                _soros[trade.pair] = 0.0
            await dbx.db.state.update_one({"_id": "soros"}, {"$set": {"carry": _soros}}, upsert=True)
        logger.info("entrada liquidada %s: %s (R$%.2f)", trade.trade_id[:8], status, profit)
    except Exception as exc:
        logger.warning("liquidação %s falhou: %s", trade.trade_id[:8], exc)


async def tick():
    cfg = await get_config()
    broker_manager.clock_offset()  # amostra o relógio da corretora a cada ciclo
    now = utcnow()
    # 1) settle open trades whose expiry has passed
    open_docs = await dbx.db.trades.find({"status": "open"}).to_list(50)
    for doc in open_docs:
        exp = doc.get("expires_at")
        if not exp:
            continue
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if now >= exp:
            await settle_trade(doc, cfg)

    # 1.5) expire pending signals that were never executed
    await dbx.db.signals.update_many(
        {"status": "pending", "expires_at": {"$lt": now}},
        {"$set": {"status": "expired"}},
    )

    # Signal generation and automatic entries run on each candle in candle_loop.


ENTRY_WINDOW_SECONDS = 12  # janela para confirmar e enviar a ordem no início da vela
PRE_SCAN_SECONDS = 15
MAX_ENTRIES_PER_CANDLE = 1
_last_scanned_open: float = 0.0
_prepared_scans: dict[float, dict] = {}


async def _closed_candles(pair: str, cfg: AppConfig, open_ts: float):
    """Obtém velas anteriores ao alvo; a última pode estar em formação na pré-análise."""
    import pandas as pd

    tf_sec = candle_size_seconds(cfg.timeframe)
    expected_last = pd.Timestamp(open_ts - tf_sec, unit="s", tz="UTC")
    for _attempt in range(3):
        df = None
        if broker_manager.connected:
            try:
                df = await broker_manager.candles(pair, count=300, size=tf_sec, include_forming=True)
            except Exception as exc:
                logger.warning("candles IQ Option %s: %s", pair, exc)
                if pair in market.BROKER_PAIRS:
                    return None
        elif pair in market.BROKER_PAIRS:
            return None
        if df is None:
            interval, period = market.TIMEFRAMES.get(cfg.timeframe, market.TIMEFRAMES["5m"])
            try:
                df = await asyncio.to_thread(market._download, pair, interval, period, True)
            except Exception as exc:
                logger.warning("candles %s: %s", pair, exc)
                return None
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        df = df[df.index < pd.Timestamp(open_ts, unit="s", tz="UTC")]
        if len(df) and df.index[-1] >= expected_last:
            return df
        await asyncio.sleep(2)
    return None  # feed não trouxe a vela recém-fechada a tempo


async def _analyze_pair(pair: str, df, cfg: AppConfig) -> dict:
    if df is None or len(df) < 60:
        return {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": "sem dados recentes da vela",
        }
    candle_pattern = market.candlestick_pattern_signal(df)
    if not candle_pattern:
        return {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": f"aguardando padrão candlestick confirmado na vela de {cfg.timeframe}",
        }
    model = neural._load(pair, cfg.timeframe)
    if model is None:
        return {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": "modelo neural ausente ou incompatível; treine novamente",
        }
    validation_accuracy = float(model["selective_accuracy"])
    validation_samples = int(model.get("selective_samples", 0))
    if validation_accuracy < 0.56:
        return {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": (
                f"aguardando validação neural: {validation_accuracy:.1%} "
                f"em {validation_samples} amostras; mínimo 56%"
            ),
        }
    prediction = await neural.predict(
        pair,
        cfg.timeframe,
        df=df,
        min_conf=cfg.min_confidence,
        aggressive=cfg.aggressive_mode,
    )
    if prediction is None:
        return {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": "sem sinal neural aprovado pelos filtros do modelo",
        }
    report = {"pair": pair, **prediction}
    if prediction["direction"] != candle_pattern["direction"]:
        report["decisao"] = (
            f"padrão {', '.join(candle_pattern['patterns'])} aponta "
            f"{candle_pattern['direction']}; direção neural divergente"
        )
        return report
    report["indicators"] = {
        **prediction["indicators"],
        "padrões_candlestick": candle_pattern["patterns"],
    }
    report["decisao"] = (
        f"pré-sinal {', '.join(candle_pattern['patterns'])} em formação; "
        "aguardando confirmação no fechamento"
    )
    return report


async def prepare_next_candle(open_ts: float) -> None:
    """Pre-calc candidates in the last seconds before the target candle opens."""
    cfg = await get_config()
    cfg = cfg.model_copy(
        update={"timeframe": NEURAL_ENTRY_TIMEFRAME, "expiry_minutes": NEURAL_ENTRY_EXPIRY_MINUTES}
    )
    now_brt = datetime.now(BRT)
    weekend = now_brt.weekday() >= 5
    weekend_broker_pairs_allowed = (
        weekend
        and broker_manager.connected
        and any(pair in market.BROKER_PAIRS for pair in cfg.pairs)
    )
    candle_open = datetime.fromtimestamp(open_ts, tz=timezone.utc)
    if cfg.schedule_enabled and not schedule_ok(
        cfg, allow_weekend_broker_pairs=weekend_broker_pairs_allowed, now=now_brt
    ):
        _prepared_scans[open_ts] = {"reports": [], "note": "fora do horário de operação"}
        return

    session_pairs = pairs_for_session(cfg.pairs, weekend)
    unavailable_pairs = [
        pair
        for pair in session_pairs
        if pair in market.BROKER_PAIRS
        and (
            not broker_manager.connected
            or not broker_manager.binary_pair_is_open(pair)
            or pair in broker_manager.suspended_pairs
        )
    ]
    pairs = [pair for pair in session_pairs if pair not in unavailable_pairs]
    frames = await asyncio.gather(*[_closed_candles(pair, cfg, open_ts) for pair in pairs])
    reports = [
        {
            "pair": pair,
            "direction": None,
            "confidence": 0.0,
            "decisao": "ativo fechado, suspenso ou sem disponibilidade confirmada pela IQ Option",
        }
        for pair in unavailable_pairs
    ]
    for pair, df in zip(pairs, frames):
        try:
            reports.append(await _analyze_pair(pair, df, cfg))
        except Exception:
            logger.exception("pré-análise neural falhou em %s", pair)
            reports.append(
                {"pair": pair, "direction": None, "confidence": 0.0, "decisao": "falha na pré-análise neural"}
            )
    configured_pairs_count = len(set(cfg.pairs))
    pair_scope = (
        f"{len(session_pairs)} de {configured_pairs_count}"
        if configured_pairs_count > len(session_pairs)
        else str(len(session_pairs))
    )
    _prepared_scans[open_ts] = {
        "reports": reports,
        "note": f"pré-análise concluída antes da abertura entre {pair_scope} pares selecionados",
    }


async def _scan_neural_and_enter(open_ts: float):
    """Legacy neural scanner, retained for diagnostics but not used by the Agon."""
    cfg = await get_config()
    cfg = cfg.model_copy(
        update={"timeframe": NEURAL_ENTRY_TIMEFRAME, "expiry_minutes": NEURAL_ENTRY_EXPIRY_MINUTES}
    )
    candle_open = datetime.fromtimestamp(open_ts, tz=timezone.utc)
    prepared = _prepared_scans.pop(open_ts, None)
    brt_now = datetime.now(BRT)
    weekend = brt_now.weekday() >= 5
    weekend_broker_pairs_allowed = (
        weekend
        and broker_manager.connected
        and any(pair in market.BROKER_PAIRS for pair in cfg.pairs)
    )
    if cfg.schedule_enabled and not schedule_ok(
        cfg, allow_weekend_broker_pairs=weekend_broker_pairs_allowed, now=brt_now
    ):
        record_neural_scan(candle_open, [], None, "fora do horário de operação")
        return

    session_pairs = pairs_for_session(cfg.pairs, weekend)
    if prepared is None:
        await prepare_next_candle(open_ts)
        prepared = _prepared_scans.pop(open_ts, {"reports": [], "note": "pré-análise indisponível"})

    reports = list(prepared["reports"])
    if prepared["note"] == "fora do horário de operação":
        record_neural_scan(candle_open, reports, None, prepared["note"])
        return

    unavailable_pairs = {
        pair
        for pair in session_pairs
        if pair in market.BROKER_PAIRS
        and (
            not broker_manager.connected
            or not broker_manager.binary_pair_is_open(pair)
            or pair in broker_manager.suspended_pairs
        )
    }
    provisional = {
        report["pair"]: report
        for report in reports
        if report.get("direction") and report["pair"] not in unavailable_pairs
    }
    confirmation_frames = await asyncio.gather(
        *[_closed_candles(pair, cfg, open_ts) for pair in provisional]
    )
    for pair, df in zip(provisional, confirmation_frames):
        report = provisional[pair]
        try:
            if df is None or len(df) < 60:
                report.update(direction=None, decisao="confirmação da vela fechada indisponível; entrada cancelada")
                continue
            pattern = market.candlestick_pattern_signal(df)
            if not pattern or pattern["direction"] != report["direction"]:
                report.update(direction=None, decisao="padrão não confirmado no fechamento; entrada cancelada")
                continue
            prediction = await neural.predict(
                pair,
                cfg.timeframe,
                df=df,
                min_conf=cfg.min_confidence,
                aggressive=cfg.aggressive_mode,
            )
            if not prediction or prediction["direction"] != pattern["direction"]:
                report.update(direction=None, decisao="confirmação neural divergente após fechamento")
                continue
            report.update(
                prediction,
                indicators={
                    **prediction["indicators"],
                    "padrões_candlestick": pattern["patterns"],
                    "pré-analisado": True,
                },
                decisao=f"pré-analisado antes do fechamento; {', '.join(pattern['patterns'])} confirmado",
            )
        except Exception:
            logger.exception("confirmação da vela falhou em %s", pair)
            report.update(direction=None, decisao="falha ao confirmar a vela fechada")

    entries_by_pair = {}
    for report in reports:
        if not report.get("direction"):
            continue
        current = entries_by_pair.get(report["pair"])
        report_rank = (report.get("indicators", {}).get("score_neural", 0), report["confidence"])
        current_rank = (
            (current.get("indicators", {}).get("score_neural", 0), current["confidence"])
            if current
            else None
        )
        if current is None or report_rank > current_rank:
            entries_by_pair[report["pair"]] = report

    entries = sorted(
        entries_by_pair.values(),
        key=lambda r: (r.get("indicators", {}).get("score_neural", 0), r["confidence"]),
        reverse=True,
    )
    selected = entries[:MAX_ENTRIES_PER_CANDLE]
    for candidate in entries[MAX_ENTRIES_PER_CANDLE:]:
        candidate["decisao"] = (
            f"sinal aprovado, fora do limite de {MAX_ENTRIES_PER_CANDLE} entradas por vela"
        )
    opened_pairs = []
    best = None
    for index, candidate in enumerate(selected):
        late = broker_manager.now() - open_ts
        if late > ENTRY_WINDOW_SECONDS:
            for pending_candidate in selected[index:]:
                pending_candidate["decisao"] = "sinal descartado; janela de entrada encerrada"
            note = (
                f"janela de {ENTRY_WINDOW_SECONDS}s encerrada; "
                f"{len(opened_pairs)} entrada(s) aberta(s) antes do limite"
            )
            logger.info(note)
            break

        signal = Signal(
            signal_id=str(uuid.uuid4()),
            pair=candidate["pair"],
            direction=candidate["direction"],
            confidence=candidate["confidence"],
            price=candidate["price"],
            candle_at=candle_open,
            indicators={
                **candidate["indicators"],
                "origem": "SISTEMA NEURAL",
                "atraso_s": round(late, 1),
            },
            expires_at=candle_open + timedelta(seconds=ENTRY_WINDOW_SECONDS),
        )
        best_doc = signal.to_mongo()
        await dbx.db.signals.insert_one(dict(best_doc))
        logger.info(
            "sistema neural: sinal aprovado %s %s confiança=%.1f%% (%.1fs após abertura)",
            candidate["pair"],
            candidate["direction"],
            candidate["confidence"] * 100,
            late,
        )
        if broker_manager.now() - open_ts > ENTRY_WINDOW_SECONDS:
            await dbx.db.signals.update_one({"signal_id": signal.signal_id}, {"$set": {"status": "expired"}})
            note = f"entrada {candidate['pair']} cancelada — janela de {ENTRY_WINDOW_SECONDS}s encerrada"
            logger.info(note)
            break

        executed = await execute_auto_signal(cfg, best_doc)
        if executed:
            candidate["decisao"] = f"entrada {candidate['direction']} aberta"
            opened_pairs.append(candidate["pair"])
            if best is None:
                best = candidate
        else:
            candidate["decisao"] = best_doc.get("error") or "sinal não executado; consulte o estado/erro do sinal"

    configured_pairs_count = len(set(cfg.pairs))
    pair_scope = (
        f"{len(session_pairs)} de {configured_pairs_count}"
        if configured_pairs_count > len(session_pairs)
        else str(len(session_pairs))
    )
    note = (
        f"{len(opened_pairs)} entrada(s) aberta(s) de até {MAX_ENTRIES_PER_CANDLE}; "
        f"{len(entries)} sinal(is) aprovado(s) entre {pair_scope} pares selecionados"
    )
    record_neural_scan(candle_open, reports, best, note, opened_pairs)


async def scan_and_enter(open_ts: float):
    """Run the original 30–70% retracement strategy on EURUSD-OTC."""
    cfg = await get_config()
    pair = agon.ATIVO_AGON
    entry_cfg = cfg.model_copy(
        update={
            "timeframe": NEURAL_ENTRY_TIMEFRAME,
            "expiry_minutes": NEURAL_ENTRY_EXPIRY_MINUTES,
            "pairs": [pair],
            "stake": agon.VALOR_AGON,
            "soros_enabled": False,
            "daily_profit_target": cfg.daily_profit_target or agon.META_DIARIA_AGON,
        }
    )
    candle_open = datetime.fromtimestamp(open_ts, tz=timezone.utc)
    weekend = datetime.now(BRT).weekday() >= 5
    weekend_pair_allowed = weekend and broker_manager.connected and pair in market.BROKER_PAIRS

    def report(direction: str | None, decision: str, confidence: float = 0.0) -> dict:
        return {
            "pair": pair,
            "direction": direction,
            "confidence": confidence,
            "decisao": decision,
            "indicators": {"estrategia": "retração confirmada de 30–70%"},
        }

    if cfg.schedule_enabled and not schedule_ok(
        cfg, allow_weekend_broker_pairs=weekend_pair_allowed, now=datetime.now(BRT)
    ):
        result = report(None, "fora do horário de operação")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return
    if not broker_manager.connected:
        if not await broker_manager.ensure_connected():
            result = report(None, "IQ Option desconectada")
            record_neural_scan(candle_open, [result], None, result["decisao"])
            return
    if not broker_manager.connected:
        result = report(None, "IQ Option desconectada")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return
    try:
        discovered = await broker_manager.discover_binary_currency_pairs()
        market.register_binary_currency_pairs(discovered)
    except BrokerError as exc:
        logger.warning("não foi possível atualizar o ativo AGON antes da entrada: %s", exc)
    if not broker_manager.binary_pair_is_open(pair) or pair in broker_manager.suspended_pairs:
        result = report(None, "EURUSD-OTC fechado ou indisponível na IQ Option")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return

    if broker_manager.now() - open_ts > ENTRY_WINDOW_SECONDS:
        result = report(None, "janela de entrada encerrada")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return

    df = await _closed_candles(pair, entry_cfg, open_ts)
    if df is None or len(df) < 2:
        result = report(None, "sem duas velas fechadas recentes")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return
    if broker_manager.now() - open_ts > ENTRY_WINDOW_SECONDS:
        result = report(None, "janela de entrada encerrada durante a leitura das velas")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return

    candles = [
        {
            "open": float(row["Open"]),
            "high": float(row["High"]),
            "low": float(row["Low"]),
            "close": float(row["Close"]),
        }
        for _, row in df.tail(2).iterrows()
    ]
    direction = agon.tem_retracao(candles)
    if direction is None:
        result = report(None, "sem retração confirmada de 30–70%")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return

    signal = Signal(
        signal_id=str(uuid.uuid4()),
        pair=pair,
        direction=direction,
        confidence=0.65,
        price=candles[-1]["close"],
        candle_at=candle_open,
        indicators={
            "origem": "AGON · RETRAÇÃO",
            "estrategia": "retração confirmada de 30–70%",
            "valor_entrada": agon.VALOR_AGON,
        },
        expires_at=candle_open + timedelta(seconds=ENTRY_WINDOW_SECONDS),
    )
    signal_doc = signal.to_mongo()
    await dbx.db.signals.insert_one(dict(signal_doc))
    if broker_manager.now() - open_ts > ENTRY_WINDOW_SECONDS:
        await dbx.db.signals.update_one(
            {"signal_id": signal.signal_id},
            {"$set": {"status": "expired", "error": "janela de entrada encerrada"}},
        )
        result = report(None, "janela de entrada encerrada")
        record_neural_scan(candle_open, [result], None, result["decisao"])
        return

    executed = await execute_auto_signal(entry_cfg, signal_doc)
    result = report(direction, f"entrada {direction} aberta" if executed else signal_doc.get("error", "entrada não aberta"), 0.65)
    record_neural_scan(
        candle_open,
        [result],
        result if executed else None,
        result["decisao"],
        [pair] if executed else [],
    )


async def candle_loop():
    """Wait for each one-minute candle and run the original Agon strategy."""
    global _last_scanned_open
    while True:
        try:
            tf_sec = candle_size_seconds(NEURAL_ENTRY_TIMEFRAME)
            now = broker_manager.now()
            next_open = (now // tf_sec + 1) * tf_sec
            await asyncio.sleep(max(0.0, next_open - now))
            if next_open != _last_scanned_open:
                _last_scanned_open = next_open
                await scan_and_enter(next_open)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("varredura do Agon falhou")
            await asyncio.sleep(5)


async def train_all(pairs: list[str], timeframe: str):
    if _training["running"]:
        return
    _training.update(running=True, progress="iniciando")
    try:
        cfg = await get_config()
        train_cfg = cfg.model_copy(
            update={"timeframe": timeframe, "expiry_minutes": NEURAL_ENTRY_EXPIRY_MINUTES}
        )
        horizon = horizon_for(train_cfg)
        for i, pair in enumerate(pairs):
            df = None
            is_broker_pair = pair in market.BROKER_PAIRS
            if broker_manager.connected:
                try:
                    df = await broker_manager.candles(
                        pair, count=TRAINING_CANDLE_COUNT, size=candle_size_seconds(timeframe)
                    )
                except Exception as exc:
                    logger.warning("feed IQ Option no treino de %s falhou: %s", pair, exc)
                    if is_broker_pair:
                        continue
            elif is_broker_pair:
                _training["progress"] = f"{pair}: requer corretora conectada"
                continue
            _training["progress"] = f"treinando {pair} ({i + 1}/{len(pairs)})"
            try:
                res = await neural.train_pair(pair, timeframe, df=df, horizon=horizon)
                model = NeuralModel(
                    key=f"{pair}_{timeframe}",
                    pair=pair,
                    timeframe=timeframe,
                    accuracy=res["accuracy"],
                    samples=res["samples"],
                    selective_accuracy=res["selective_accuracy"],
                    coverage=res["coverage"],
                    threshold=res["threshold"],
                    selective_samples=res["selective_samples"],
                    version=neural.MODEL_VERSION,
                    horizon=horizon,
                )
                await dbx.db.neural_models.update_one(
                    {"key": model.key}, {"$set": model.to_mongo()}, upsert=True
                )
                logger.info(
                    "modelo %s treinado: acc=%.1f%%, validação seletiva=%.1f%% (%s amostras)",
                    model.key,
                    res["accuracy"] * 100,
                    res["selective_accuracy"] * 100,
                    res["selective_samples"],
                )
            except Exception as exc:
                logger.warning("treino %s falhou: %s", pair, exc)
        _training["progress"] = "concluído"
    finally:
        _training["running"] = False


def start_training(pairs: list[str], timeframe: str) -> bool:
    if _training["running"]:
        return False
    asyncio.create_task(train_all(pairs, timeframe))
    return True


async def maybe_autotrain():
    cfg = await get_config()
    pairs = [p for p in cfg.pairs if p not in market.BROKER_PAIRS or broker_manager.connected]
    if not pairs:
        return
    timeframe = NEURAL_ENTRY_TIMEFRAME
    train_cfg = cfg.model_copy(update={"timeframe": timeframe, "expiry_minutes": NEURAL_ENTRY_EXPIRY_MINUTES})
    keys = [f"{pair}_{timeframe}" for pair in pairs]
    models = await dbx.db.neural_models.find({"key": {"$in": keys}}).to_list(len(keys))
    by_key = {model.get("key"): model for model in models}
    now = utcnow()
    expected_horizon = horizon_for(train_cfg)

    needs_training = []
    for pair, key in zip(pairs, keys):
        model = by_key.get(key)
        trained_at = model.get("trained_at") if model else None
        if isinstance(trained_at, str):
            try:
                trained_at = datetime.fromisoformat(trained_at.replace("Z", "+00:00"))
            except ValueError:
                trained_at = None
        if trained_at and trained_at.tzinfo is None:
            trained_at = trained_at.replace(tzinfo=timezone.utc)
        model_path = neural.MODELS_DIR / f"{key}_v{neural.MODEL_VERSION}.joblib"
        if (
            model is None
            or model.get("version") != neural.MODEL_VERSION
            or model.get("horizon") != expected_horizon
            or trained_at is None
            or now - trained_at >= AUTO_TRAIN_MAX_AGE
            or not model_path.exists()
        ):
            needs_training.append(pair)

    if needs_training:
        logger.info("auto-treino necessário para %s", ", ".join(needs_training))
        start_training(pairs, timeframe)


async def engine_loop():
    logger.info("motor neural iniciado (ciclo de %ss)", TICK_SECONDS)
    try:
        state = await dbx.db.state.find_one({"_id": "soros"})
        if state:
            _soros.update({k: float(v) for k, v in (state.get("carry") or {}).items()})
    except Exception:
        logger.exception("falha ao carregar estado do Soros")
    try:
        await maybe_autotrain()
    except Exception:
        logger.exception("auto-treino inicial falhou")
    loop = asyncio.get_running_loop()
    last_autotrain_check = loop.time()
    last_binary_pair_refresh = 0.0
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("ciclo do motor falhou")
        if (
            broker_manager.connected
            and loop.time() - last_binary_pair_refresh >= BINARY_PAIR_REFRESH_SECONDS
        ):
            last_binary_pair_refresh = loop.time()
            try:
                discovered_pairs = await broker_manager.discover_binary_currency_pairs()
                market.register_binary_currency_pairs(discovered_pairs)
            except BrokerError as exc:
                logger.warning("não foi possível atualizar disponibilidade dos pares: %s", exc)
        if loop.time() - last_autotrain_check >= AUTO_TRAIN_CHECK_SECONDS:
            last_autotrain_check = loop.time()
            try:
                await maybe_autotrain()
            except Exception:
                logger.exception("verificação periódica de auto-treino falhou")
        await asyncio.sleep(TICK_SECONDS)


def start(app) -> None:
    if not hasattr(app.state, "engine_task"):
        app.state.engine_task = asyncio.create_task(engine_loop())
        app.state.candle_task = asyncio.create_task(candle_loop())


def stop(app) -> None:
    for name in ("engine_task", "candle_task"):
        task = getattr(app.state, name, None)
        if task:
            task.cancel()
