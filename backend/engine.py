import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import dbx
import market
import neural
from broker import BrokerError, broker_manager
from models import DEFAULT_PAIRS, AppConfig, NeuralModel, Signal, Trade, utcnow

logger = logging.getLogger(__name__)

TICK_SECONDS = 20
AUTO_TRAIN_CHECK_SECONDS = 3600
AUTO_TRAIN_MAX_AGE = timedelta(hours=24)
BRT = ZoneInfo("America/Sao_Paulo")
_training = {"running": False, "progress": "inativo"}


def schedule_ok(cfg: AppConfig, allow_weekend_otc: bool = False, now: datetime | None = None) -> bool:
    """Respeita as janelas nos dias úteis e permite OTC conectado 24h no fim de semana."""
    if not cfg.schedule_enabled:
        return True
    now = now or datetime.now(BRT)
    if now.weekday() >= 5:  # sábado=5, domingo=6
        return allow_weekend_otc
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
    if cfg.schedule == legacy_default_schedule:
        cfg.schedule[0]["start"] = "07:00"
        changed = True
    if cfg.pairs == ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD"]:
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


def horizon_for(cfg: AppConfig) -> int:
    """Velas à frente que a IA prevê = duração da expiração no tempo gráfico."""
    tf_min = market.TF_MINUTES.get(cfg.timeframe, 5)
    return max(1, round(cfg.expiry_minutes / tf_min))


def candle_size_seconds(timeframe: str) -> int:
    return market.TF_MINUTES.get(timeframe, 5) * 60


def pairs_for_session(pairs: list[str], weekend: bool) -> list[str]:
    return [pair for pair in pairs if not weekend or pair.endswith("-OTC")]


def next_amount(cfg: AppConfig, pair: str) -> float:
    if cfg.soros_enabled:
        return round(cfg.stake + _soros.get(pair, 0.0), 2)
    return cfg.stake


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
    order_id = await broker_manager.buy(pair, direction, amt, cfg.expiry_minutes)
    broker_name, mode, entry_price = "iqoption", cfg.account_mode, None

    trade = Trade(
        trade_id=str(uuid.uuid4()),
        signal_id=signal_id,
        pair=pair,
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
        return False
    amount = next_amount(cfg, signal["pair"])
    ok, reason = await risk_ok(cfg, amount)
    if not ok:
        await dbx.db.signals.update_one(
            {"signal_id": signal["signal_id"]}, {"$set": {"status": "no_trade"}}
        )
        logger.info("entrada automática bloqueada %s: %s", signal["pair"], reason)
        return False
    try:
        trade = await open_trade(
            cfg, signal["pair"], signal["direction"], signal_id=signal["signal_id"], amount=amount
        )
    except (BrokerError, RuntimeError) as exc:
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
    brt_now = datetime.now(BRT)
    weekend = brt_now.weekday() >= 5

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

    # 2) a geração de sinais e as entradas acontecem SÓ na abertura de cada vela (candle_loop)


ENTRY_WINDOW_SECONDS = 12  # a ordem precisa sair nos primeiros segundos da vela nova
_last_scanned_open: float = 0.0


async def _closed_candles(pair: str, cfg: AppConfig, open_ts: float):
    """Velas fechadas até a abertura da vela atual. Garante que a última vela é a que
    acabou de fechar (evita analisar dado atrasado e entrar no meio da vela)."""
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
                if pair.endswith("-OTC"):
                    return None
        elif pair.endswith("-OTC"):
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


async def scan_and_enter(open_ts: float):
    """Na abertura da vela: todos os agentes analisam todos os pares em paralelo,
    o coordenador escolhe a melhor entrada e a ordem é enviada imediatamente."""
    import time as _time

    import agents

    cfg = await get_config()
    candle_open = datetime.fromtimestamp(open_ts, tz=timezone.utc)
    brt_now = datetime.now(BRT)
    weekend = brt_now.weekday() >= 5
    weekend_otc_allowed = weekend and broker_manager.connected and any(p.endswith("-OTC") for p in cfg.pairs)
    if cfg.schedule_enabled and not schedule_ok(cfg, allow_weekend_otc=weekend_otc_allowed, now=brt_now):
        agents.record_scan(candle_open, [], None, "fora do horário de operação")
        return

    pairs = pairs_for_session(cfg.pairs, weekend)
    frames = await asyncio.gather(*[_closed_candles(p, cfg, open_ts) for p in pairs])
    reports = []
    for pair, df in zip(pairs, frames):
        if df is None or len(df) < 60:
            reports.append({"pair": pair, "direction": None, "score": 0, "agentes": [], "decisao": "sem dados da vela"})
            continue
        try:
            reports.append(await agents.analyze_pair(pair, cfg, df))
        except Exception as exc:
            logger.warning("agentes falharam em %s: %s", pair, exc)

    entries = [r for r in reports if r.get("direction")]
    best = max(entries, key=lambda r: r["score"], default=None)
    late = broker_manager.now() - open_ts
    note = f"{len(entries)} entrada(s) possível(is) entre {len(pairs)} pares"
    if best and late > ENTRY_WINDOW_SECONDS:
        note = f"melhor entrada {best['pair']} descartada — análise terminou {late:.0f}s após a abertura"
        logger.info(note)
        best_doc = None
    elif best:
        signal = Signal(
            signal_id=str(uuid.uuid4()),
            pair=best["pair"],
            direction=best["direction"],
            confidence=best["confidence"],
            price=best["price"],
            candle_at=candle_open,
            indicators={**best["indicators"], "agentes": best["agentes"], "atraso_s": round(late, 1)},
            expires_at=candle_open + timedelta(seconds=ENTRY_WINDOW_SECONDS),
        )
        best_doc = signal.to_mongo()
        await dbx.db.signals.insert_one(dict(best_doc))
        logger.info("agentes: melhor entrada %s %s score=%.2f (%.1fs após abertura)",
                    best["pair"], best["direction"], best["score"], late)
        # confere de novo o atraso logo antes da ordem — nunca entra no meio da vela
        if broker_manager.now() - open_ts > ENTRY_WINDOW_SECONDS:
            await dbx.db.signals.update_one({"signal_id": signal.signal_id}, {"$set": {"status": "expired"}})
            note = f"entrada {best['pair']} cancelada — janela de {ENTRY_WINDOW_SECONDS}s encerrada"
            logger.info(note)
        else:
            executed = await execute_auto_signal(cfg, best_doc)
            if not executed:
                note = f"oportunidade em {best['pair']} encontrada, mas a entrada não foi enviada (execução automática desligada ou limite de risco)"
                best_doc = None
    else:
        best_doc = None
    agents.record_scan(candle_open, reports, best if best_doc else None, note)


async def candle_loop():
    """Dorme até a abertura exata da próxima vela e dispara a varredura dos agentes."""
    import time as _time

    global _last_scanned_open
    while True:
        try:
            cfg = await get_config()
            tf_sec = candle_size_seconds(cfg.timeframe)
            now = broker_manager.now()
            next_open = (now // tf_sec + 1) * tf_sec
            await asyncio.sleep(max(0.0, next_open - now) + 0.8)
            if next_open != _last_scanned_open:
                _last_scanned_open = next_open
                await scan_and_enter(next_open)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("varredura dos agentes falhou")
            await asyncio.sleep(5)


async def train_all(pairs: list[str], timeframe: str):
    if _training["running"]:
        return
    _training.update(running=True, progress="iniciando")
    try:
        horizon = horizon_for(await get_config())
        for i, pair in enumerate(pairs):
            df = None
            is_otc = pair.endswith("-OTC")
            if broker_manager.connected:
                try:
                    df = await broker_manager.candles(
                        pair, count=1000, size=candle_size_seconds(timeframe)
                    )
                except Exception as exc:
                    logger.warning("feed IQ Option no treino de %s falhou: %s", pair, exc)
                    if is_otc:
                        continue
            elif is_otc:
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
                logger.info("modelo %s treinado: acc=%.1f%%", model.key, res["accuracy"] * 100)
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
    pairs = [p for p in cfg.pairs if not p.endswith("-OTC") or broker_manager.connected]
    if not pairs:
        return
    keys = [f"{pair}_{cfg.timeframe}" for pair in pairs]
    models = await dbx.db.neural_models.find({"key": {"$in": keys}}).to_list(len(keys))
    by_key = {model.get("key"): model for model in models}
    now = utcnow()
    expected_horizon = horizon_for(cfg)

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
        start_training(pairs, cfg.timeframe)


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
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("ciclo do motor falhou")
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
