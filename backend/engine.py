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

    executed_pair = pair
    try:
        order_id = await broker_manager.buy(executed_pair, direction, amt, cfg.expiry_minutes)
    except BrokerError as exc:
        unavailable = any(marker in str(exc).lower() for marker in (
            "suspenso", "indisponível", "not available", "suspended", "temporarily unavailable"
        ))
        fallback_pair = f"{pair}-OTC" if not pair.endswith("-OTC") else None
        supported_otc = {"EURUSD", "GBPUSD", "USDJPY", "USDCHF", "EURJPY", "EURGBP"}
        if unavailable and fallback_pair and pair in supported_otc:
            try:
                await broker_manager.refresh_available_pairs([fallback_pair])
            except Exception:
                pass
            if fallback_pair not in broker_manager.suspended_pairs:
                logger.info("ativo %s indisponível; tentando fallback %s", pair, fallback_pair)
                executed_pair = fallback_pair
                order_id = await broker_manager.buy(executed_pair, direction, amt, cfg.expiry_minutes)
            else:
                raise
        else:
            raise

    broker_name, mode, entry_price = "iqoption", cfg.account_mode, None

    trade = Trade(
        trade_id=str(uuid.uuid4()),
        signal_id=signal_id,
        pair=executed_pair,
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
        "entrada aberta %s %s %s US$%.2f (%s%s)",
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


def best_signal(signals: list[dict]) -> dict | None:
    candle_times = [signal.get("candle_at") for signal in signals if signal.get("candle_at") is not None]
    if candle_times:
        latest_candle = max(candle_times)
        signals = [signal for signal in signals if signal.get("candle_at") == latest_candle]
    return max(
        signals,
        key=lambda signal: (
            signal.get("indicators", {}).get("origem") == "SCRIPT PANO+SETA ROXA",
            float(signal["confidence"]),
        ),
        default=None,
    )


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
        logger.info("entrada liquidada %s: %s (US$%.2f)", trade.trade_id[:8], status, profit)
    except Exception as exc:
        logger.warning("liquidação %s falhou: %s", trade.trade_id[:8], exc)


async def tick():
    cfg = await get_config()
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

    # 2) geração de sinais — respeita o horário de operação (seg–sex, janelas configuradas)
    weekend_otc_allowed = weekend and broker_manager.connected and any(
        pair.endswith("-OTC") for pair in cfg.pairs
    )
    if cfg.schedule_enabled and not schedule_ok(cfg, allow_weekend_otc=weekend_otc_allowed, now=brt_now):
        return
    if cfg.auto_trade:
        pending_signals = await dbx.db.signals.find(
            {"status": "pending", "expires_at": {"$gte": now}}
        ).to_list(100)
        active_pairs = set(pairs_for_session(cfg.pairs, weekend))
        pending_signals = [signal for signal in pending_signals if signal.get("pair") in active_pairs]
        candidate = best_signal(pending_signals)
        if candidate:
            await execute_auto_signal(cfg, candidate)
            return

    candidates = []
    for pair in pairs_for_session(cfg.pairs, weekend):
        is_otc = pair.endswith("-OTC")
        pred_df = None
        if broker_manager.connected:
            try:
                pred_df = await broker_manager.candles(
                    pair, count=500, size=candle_size_seconds(cfg.timeframe)
                )
            except Exception as exc:
                logger.warning("candles IQ Option %s: %s", pair, exc)
                if is_otc:
                    continue
        elif is_otc:
            continue

        if pred_df is None:
            try:
                pred_df = await market.get_candles(pair, cfg.timeframe)
            except Exception as exc:
                logger.warning("candles %s: %s", pair, exc)
                continue

        pred = market.red_candle_put_signal(pred_df) if cfg.sell_on_red_candle else None
        if pred is None:
            pred = market.pano_seta_signal(pred_df)
        if pred:
            snap = market.latest_snapshot(pred_df, cfg.timeframe)
            if not snap or not snap["fresh"]:
                pred = None
        if pred is None:
            pred = await neural.predict(
                pair,
                cfg.timeframe,
                df=pred_df,
                min_conf=cfg.min_confidence,
                aggressive=cfg.aggressive_mode,
            )
        if not pred:
            continue
        if await dbx.db.signals.count_documents(
            {
                "pair": pair,
                "candle_at": pred["candle_at"],
                "status": {"$in": ["pending", "executed", "no_trade"]},
            }
        ):
            continue

        signal = Signal(
            signal_id=str(uuid.uuid4()),
            pair=pair,
            direction=pred["direction"],
            confidence=round(pred["confidence"], 4),
            price=pred["price"],
            candle_at=pred["candle_at"],
            indicators=pred["indicators"],
            expires_at=now + timedelta(minutes=cfg.expiry_minutes),
        )
        candidates.append(signal.to_mongo())

    best = best_signal(candidates)
    if best:
        await dbx.db.signals.insert_one(best)
        logger.info(
            "melhor sinal do ciclo %s %s conf=%.1f%% entre %d candidatas",
            best["pair"], best["direction"], best["confidence"] * 100, len(candidates),
        )
        await execute_auto_signal(cfg, best)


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


def stop(app) -> None:
    task = getattr(app.state, "engine_task", None)
    if task:
        task.cancel()
