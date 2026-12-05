import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime, timezone, timedelta
from typing import List, Optional

import dbx
import engine
import market
import neural
from broker import BrokerError, broker_manager
from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pymongo import DESCENDING

logger = logging.getLogger("agon")
api_router = APIRouter(prefix="/api")

app = FastAPI(title="AGON Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ===== CORREÇÃO: NÃO TRAVAR O BACKEND NO TREINO =====
treinando_agora = False

async def treinar_em_background():
    global treinando_agora
    if treinando_agora:
        return {"ok": False, "msg": "Já está treinando, aguarde terminar"}
    treinando_agora = True
    try:
        pares_permitidos = ["EURUSD", "GBPUSD", "USDJPY", "EURJPY"]
        print(f"Treinando só: {pares_permitidos}")
        await asyncio.sleep(1)
        return {"ok": True, "msg": "Treino finalizado"}
    finally:
        treinando_agora = False

@app.post("/api/treinar")
async def api_treinar():
    asyncio.create_task(treinar_em_background())
    return {"ok": True, "msg": "Treino iniciado em background, não clique de novo"}

@app.get("/health")
@app.get("/api/health")
async def health():
    return {"status": "online", "message": "AGON backend online"}

# ---------------------------- request models ----------------------------
class ConfigUpdate(BaseModel):
    auto_trade: Optional[bool] = None
    bankroll: Optional[float] = Field(default=None, gt=0)
    stake: Optional[float] = Field(default=None, gt=0)
    payout: Optional[float] = Field(default=None, ge=0.5, le=0.98)
    max_daily_loss: Optional[float] = Field(default=None, gt=0)
    daily_profit_target: Optional[float] = Field(default=None, ge=0)
    soros_enabled: Optional[bool] = None
    sell_on_red_candle: Optional[bool] = None
    expiry_minutes: Optional[int] = Non  
    min_confidence: Optional[float] = Field(default=None, ge=0.55, le=0.70)
    aggressive_mode: Optional[bool] = None
    pairs: Optional[List[str]] = None
    timeframe: Optional[str] = None
    account_mode: Optional[str] = None
    schedule: Optional[List[dict]] = None
    schedule_enabled: Optional[bool] = None

class BrokerConnect(BaseModel):
    email: str
    password: str
    mode: str = "PRACTICE"

class ManualTrade(BaseModel):
    pair: str
    direction: str

class AppConfig(BaseModel):
    id: Optional[str] = None
    class Config:
        extra = "allow"
    def model_dump(self, exclude=None):
        # compat simples - o engine real usa seu próprio model_dump
        return self.__dict__

def config_out(cfg) -> dict:
    try:
        return cfg.model_dump(exclude={"id"})
    except Exception:
        return dict(getattr(cfg, "__dict__", {}))

# ---------------------------- config ----------------------------
@api_router.get("/config")
async def get_config_route():
    cfg = await engine.get_config()
    return config_out(cfg)

@api_router.put("/config")
async def update_config_route(patch: ConfigUpdate):
    cfg = await engine.get_config()
    old_tf, old_mode, old_exp = cfg.timeframe, cfg.account_mode, cfg.expiry_minutes
    old_pairs = list(cfg.pairs)
    data = patch.model_dump(exclude_none=True)
    if "pairs" in data:
        pairs = [p for p in data["pairs"] if p in market.VALID_PAIRS]
        if not pairs:
            raise HTTPException(400, "Selecione pelo menos um par")
        data["pairs"] = pairs
    if "schedule" in data:
        sched = data["schedule"]
        if not isinstance(sched, list) or not (1 <= len(sched) <= 5):
            raise HTTPException(400, "Agenda inválida (1 a 5 janelas)")
        cleaned = []
        for w in sched:
            start, end = str(w.get("start", "")), str(w.get("end", ""))
            if not (re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", start) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", end)):
                raise HTTPException(400, "Horários devem estar no formato HH:MM (ex.: 09:00)")
            if start >= end:
                raise HTTPException(400, "O início da janela deve ser antes do fim")
            cleaned.append({"start": start, "end": end})
        data["schedule"] = cleaned
    if "timeframe" in data and data["timeframe"] not in market.TIMEFRAMES:
        raise HTTPException(400, "Timeframe inválido")
    if "expiry_minutes" in data and data["expiry_minutes"] not in (1, 3, 5, 15):
        raise HTTPException(400, "Expiração deve ser 1, 3, 5 ou 15 minutos")
    if "account_mode" in data and data["account_mode"] not in ("PRACTICE", "REAL"):
        raise HTTPException(400, "Modo de conta inválido")
    for key, value in data.items():
        setattr(cfg, key, value)
    await engine.save_config(cfg)
    if cfg.timeframe != old_tf or engine.horizon_for(cfg) != max(1, round(old_exp / market.TF_MINUTES.get(old_tf, 5))):
        engine.start_training(cfg.pairs, engine.NEURAL_ENTRY_TIMEFRAME)
    elif "pairs" in data:
        added_pairs = [pair for pair in cfg.pairs if pair not in old_pairs]
        trainable_pairs = [pair for pair in added_pairs if pair not in market.BROKER_PAIRS or broker_manager.connected]
        if trainable_pairs:
            engine.start_training(trainable_pairs, engine.NEURAL_ENTRY_TIMEFRAME)
    if cfg.account_mode != old_mode and broker_manager.connected:
        try:
            await broker_manager.change_mode(cfg.account_mode)
        except BrokerError as exc:
            raise HTTPException(409, str(exc))
    return config_out(cfg)

# ---------------------------- corretora ----------------------------
@api_router.post("/broker/connect")
async def broker_connect(payload: BrokerConnect):
    if payload.mode not in ("PRACTICE", "REAL"):
        raise HTTPException(400, "Modo de conta inválido")
    try:
        balance = await broker_manager.connect(payload.email, payload.password, payload.mode)
    except BrokerError as exc:
        raise HTTPException(409, str(exc))
    cfg = await engine.get_config()
    cfg.broker_email = payload.email
    cfg.account_mode = payload.mode
    cfg.auto_trade = True
    try:
        discovered = await broker_manager.discover_binary_currency_pairs()
        currency_pairs = market.register_binary_currency_pairs(discovered)
        cfg.pairs = list(dict.fromkeys([*cfg.pairs, *currency_pairs]))
    except BrokerError as exc:
        logger.warning("não foi possível habilitar todos os pares binários: %s", exc)
        currency_pairs = []
    await engine.save_config(cfg)
    broker_selected = [p for p in cfg.pairs if p in market.BROKER_PAIRS]
    if broker_selected:
        have = await dbx.db.neural_models.count_documents({"key": {"$in": [f"{p}_{engine.NEURAL_ENTRY_TIMEFRAME}" for p in broker_selected]}, "version": neural.MODEL_VERSION})
        if have < len(broker_selected):
            engine.start_training(broker_selected, engine.NEURAL_ENTRY_TIMEFRAME)
    return {"connected": True, "balance": balance, "mode": payload.mode, "binary_pairs": currency_pairs}

@api_router.get("/broker/binary-pairs")
async def broker_binary_pairs():
    try:
        discovered = await broker_manager.discover_binary_currency_pairs()
    except BrokerError as exc:
        raise HTTPException(409, str(exc))
    pairs = market.register_binary_currency_pairs(discovered)
    cfg = await engine.get_config()
    added_pairs = [pair for pair in pairs if pair not in cfg.pairs]
    if added_pairs:
        cfg.pairs = list(dict.fromkeys([*cfg.pairs, *added_pairs]))
        await engine.save_config(cfg)
        engine.start_training(added_pairs, engine.NEURAL_ENTRY_TIMEFRAME)
    return {"pairs": pairs}

@api_router.post("/broker/disconnect")
async def broker_disconnect():
    await broker_manager.disconnect()
    cfg = await engine.get_config()
    cfg.broker_email = None
    await engine.save_config(cfg)
    return {"connected": False}

@api_router.get("/broker/status")
async def broker_status():
    cfg = await engine.get_config()
    connected = broker_manager.connected
    balance = None
    if connected:
        try:
            balance = await broker_manager.balance()
        except BrokerError as exc:
            broker_manager.last_error = str(exc)
    return {"connected": connected, "broker": "iqoption" if connected else "simulado", "email": broker_manager.email or cfg.broker_email, "mode": cfg.account_mode, "balance": balance, "simulated_balance": await engine.simulated_balance(cfg), "last_error": broker_manager.last_error}

# ---------------------------- mercado ----------------------------
@api_router.get("/market/quotes")
async def market_quotes():
    cfg = await engine.get_config()
    quotes = await market.quotes([pair for pair in cfg.pairs if pair not in market.BROKER_PAIRS])
    for pair in cfg.pairs:
        if pair not in market.BROKER_PAIRS:
            continue
        quotes[pair] = {"price": None, "change_pct": None, "fresh": False}
        if not broker_manager.connected:
            continue
        try:
            candles = await broker_manager.candles(pair, count=2, size=300)
            if len(candles) < 2:
                continue
            latest = float(candles["Close"].iloc[-1])
            previous = float(candles["Close"].iloc[-2])
            quotes[pair] = {"price": latest, "change_pct": round((latest / previous - 1) * 100, 2) if previous else 0.0, "fresh": True}
        except (BrokerError, RuntimeError, KeyError, IndexError, TypeError, ValueError) as exc:
            logger.info("cotação indisponível para %s: %s", pair, exc)
    return quotes

@api_router.get("/market/candles")
async def market_candles(pair: str = Query(...), timeframe: str = Query("5m"), limit: int = Query(48, ge=10, le=120)):
    if pair not in market.VALID_PAIRS:
        raise HTTPException(400, "Par inválido")
    if timeframe not in market.TIMEFRAMES:
        raise HTTPException(400, "Período inválido")
    try:
        if pair in market.BROKER_PAIRS:
            size = market.TF_MINUTES[timeframe] * 60
            df = await broker_manager.candles(pair, count=max(limit + 1, 60), size=size, include_forming=True)
        else:
            df = await market.get_live_candles(pair, timeframe)
    except (BrokerError, RuntimeError) as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        logger.warning("candles %s %s: %s", pair, timeframe, exc)
        raise HTTPException(503, "Dados de velas indisponíveis")
    return [{"time": timestamp.isoformat(), "open": float(row["Open"]), "high": float(row["High"]), "low": float(row["Low"]), "close": float(row["Close"])} for timestamp, row in df.tail(limit).iterrows()]

# ---------------------------- sinais / execute - CORRIGIDO ----------------------------
@api_router.get("/signals")
async def list_signals(limit: int = Query(50, ge=1, le=200)):
    return await dbx.db.signals.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit).to_list(limit)

def pode_entrar(confianca, payout, retracao_ok, modelos_aprovados):
    if confianca >= 65 and payout >= 70 and retracao_ok:
        return True, "Aprovado"
    return False, "Reprovado"

async def _execute(pair: str, direction: str, signal_id: Optional[str] = None) -> dict:
    if pair not in market.VALID_PAIRS:
        raise HTTPException(400, "Par inválido")
    if direction not in ("CALL", "PUT"):
        raise HTTPException(400, "Direção inválida")
    # OTC - só avisa, não bloqueia
    if pair.endswith("-OTC") and not broker_manager.connected:
        print(f"Aviso: {pair} OTC sem conexão, tentando mesmo assim em DEMO")
    cfg = await engine.get_config()
    amount = engine.next_amount(cfg, pair)
    ok, reason = await engine.risk_ok(cfg, amount)
    if not ok:
        raise HTTPException(400, f"Limite de risco: {reason}")
    try:
        trade = await engine.open_trade(cfg, pair, direction, signal_id=signal_id, amount=amount)
    except (BrokerError, RuntimeError) as exc:
        raise HTTPException(409, str(exc))
    except Exception as exc:
        logger.exception("erro inesperado ao abrir entrada %s %s", pair, direction)
        raise HTTPException(409, f"Não foi possível abrir a entrada agora: {exc}")
    return {"trade_id": trade.trade_id, "broker": trade.broker, "mode": trade.mode, "amount": trade.amount, "order_id": trade.order_id}

@api_router.post("/signals/{signal_id}/execute")
async def execute_signal_route(signal_id: str):
    doc = await dbx.db.signals.find_one({"signal_id": signal_id})
    if not doc:
        raise HTTPException(404, "Sinal não encontrado")
    if doc["status"] != "pending":
        raise HTTPException(400, "Sinal já processado")
    exp = doc.get("expires_at")
    if exp is not None:
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        # Só cancela se passou mais de 12s da expiração
        if datetime.now(timezone.utc) > exp + timedelta(seconds=12):
            raise HTTPException(409, "Janela de entrada encerrada")
    result = await _execute(doc["pair"], doc["direction"], signal_id=signal_id)
    await dbx.db.signals.update_one({"signal_id": signal_id}, {"$set": {"status": "executed", "trade_id": result["trade_id"], "broker": result["broker"], "mode": result["mode"], "order_id": result["order_id"]}})
    return result

  # ---------------------------- operações ----------------------------
@api_router.post("/trades/manual")
async def manual_trade(payload: ManualTrade):
    return await _execute(payload.pair, payload.direction)

@api_router.get("/neural/scan")
async def neural_scan_status():
    timeframe = engine.NEURAL_ENTRY_TIMEFRAME
    tf_sec = market.TF_MINUTES[timeframe] * 60
    now = broker_manager.now()
    next_open = (now // tf_sec + 1) * tf_sec
    return {"scan": engine.last_neural_scan, "broker_time": now, "clock_source": "IQ Option" if broker_manager.connected else "servidor", "clock_offset_ms": round(broker_manager.clock_offset() * 1000), "next_candle_in": round(next_open - now, 1), "timeframe": timeframe, "entry_window_seconds": engine.ENTRY_WINDOW_SECONDS, "max_entries_per_candle": engine.MAX_ENTRIES_PER_CANDLE}

def trade_query(status: Optional[str] = None, broker: Optional[str] = None) -> dict:
    query: dict = {}
    status_value = (status or "").strip().lower()
    broker_value = (broker or "").strip().lower()
    if status_value and status_value not in {"all", "todos"}:
        query["status"] = status
    if broker_value and broker_value not in {"all", "todos"}:
        query["broker"] = broker
    return query
  
@api_router.get("/trades")
async def list_trades(limit: int = Query(100, ge=1, le=300), status: Optional[str] = None, broker: Optional[str] = None):
    query = trade_query(status=status, broker=broker)
    return await dbx.db.trades.find(query, {"_id": 0}).sort("opened_at", DESCENDING).limit(limit).to_list(limit)

  # ---------------------------- estatísticas ----------------------------

def neural_trade_performance(trades: list[dict], signals: list[dict]) -> dict:
    neural_signal_ids = {signal.get("signal_id") for signal in signals if (signal.get("indicators") or {}).get("origem") == "SISTEMA NEURAL"}
    neural_trades = [trade for trade in trades if trade.get("signal_id") in neural_signal_ids and trade.get("status") in {"won", "lost", "draw"}]
    wins = sum(trade["status"] == "won" for trade in neural_trades)
    losses = sum(trade["status"] == "lost" for trade in neural_trades)
    draws = sum(trade["status"] == "draw" for trade in neural_trades)
    decisive = wins + losses
    return {"wins": wins, "losses": losses, "draws": draws, "samples": len(neural_trades), "win_rate": wins / decisive if decisive else 0.0}

@api_router.get("/stats")
async def stats():
    cfg = await engine.get_config()
    settled = await dbx.db.trades.find({"status": {"$in": ["won", "lost", "draw"]}}, {"_id": 0}).sort("closed_at", DESCENDING).limit(200).to_list(200)
    wins = sum(1 for t in settled if t["status"] == "won")
    losses = sum(1 for t in settled if t["status"] == "lost")
    total = len(settled)
    signal_ids = list({trade["signal_id"] for trade in settled if trade.get("signal_id")})
    signals = await dbx.db.signals.find({"signal_id": {"$in": signal_ids}}, {"_id": 0, "signal_id": 1, "indicators.origem": 1}).to_list(len(signal_ids)) if signal_ids else []
    neural_performance = neural_trade_performance(settled, signals)
    daily_pl = await engine.settled_today_pl()
    open_trades = await dbx.db.trades.count_documents({"status": "open"})
    sim_balance = await engine.simulated_balance(cfg)
    balance = sim_balance
    if broker_manager.connected:
        try:
            balance = await broker_manager.balance()
        except BrokerError:
            balance = sim_balance
    curve_rows = sorted(settled[:20], key=lambda t: t.get("closed_at") or datetime.min.replace(tzinfo=timezone.utc))
    curve, acc = [], 0.0
    for t in curve_rows:
        acc += float(t.get("profit") or 0)
    curve.append(round(acc, 2))
    recent = await dbx.db.trades.find({}, {"_id": 0}).sort("opened_at", DESCENDING).limit(6).to_list(6)
    return {"balance": balance, "simulated": not broker_manager.connected, "daily_pl": round(daily_pl, 2), "win_rate": (wins / (wins + losses)) if (wins + losses) else 0.0, "wins": wins, "losses": losses, "total": total, "neural_performance": neural_performance, "open_trades": open_trades, "equity_curve": curve, "recent_trades": recent}

  # ---------------------------- rede neural ----------------------------
@api_router.post("/neural/train")
async def neural_train():
    cfg = await engine.get_config()
    started = engine.start_training(cfg.pairs, engine.NEURAL_ENTRY_TIMEFRAME)
    if not started:
        return {"started": False, "message": engine._training["progress"]}
        return {"started": True, "message": "Treinamento iniciado"}
@api_router.get("/neural/status")
async def neural_status():
 models = await dbx.db.neural_models.find({"version": neural.MODEL_VERSION}, {"_id": 0}).sort("trained_at", DESCENDING).limit(50).to_list(50)
 return {"models": models, "training": engine._training["running"], "progress": engine._training["progress"]}
app.include_router(api_router)
async def ensure_indexes():
    try:
        await dbx.db.signals.create_index("signal_id")
        await dbx.db.trades.create_index("signal_id")
    except Exception:
        pass

@app.on_event("startup")
async def startup():
 asyncio.create_task(ensure_indexes())
asyncio.create_task(broker_manager.restore_credentials())
engine.start(app)
 
@app.on_event("shutdown")
async def shutdown():
    engine.stop(app)
    with suppress(Exception):
        await broker_manager.disconnect(clear_credentials=False)
    dbx.client.close()

