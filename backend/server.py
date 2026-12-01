import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime, timezone
from typing import List, Optional

import dbx
import engine
import market
import neural
from broker import BrokerError, broker_manager
from fastapi import APIRouter, FastAPI, HTTPException, Query
from models import AppConfig
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.middleware.cors import CORSMiddleware

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

INDEXES: dict[str, list[IndexModel]] = {
    "signals": [
        IndexModel([("created_at", DESCENDING)], name="created_at_desc"),
        IndexModel([("pair", ASCENDING)], name="pair"),
    ],
    "trades": [
        IndexModel([("trade_id", ASCENDING)], name="trade_id", unique=True),
        IndexModel([("status", ASCENDING)], name="status"),
        IndexModel([("opened_at", DESCENDING)], name="opened_at_desc"),
    ],
    "neural_models": [
        IndexModel([("key", ASCENDING)], name="key", unique=True),
    ],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await dbx.db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)


app = FastAPI()
api_router = APIRouter(prefix="/api")


@app.get("/health", include_in_schema=False)
@app.head("/health", include_in_schema=False)
async def health():
    return {"status": "ok"}


# alias sob /api para clientes que apontam a base para a raiz da API
@api_router.get("/health", include_in_schema=False)
async def api_health():
    return {"status": "ok"}


@api_router.get("/")
async def root():
    return {"app": "NeuroTrade AI", "status": "ok"}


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
    expiry_minutes: Optional[int] = None
    min_confidence: Optional[float] = Field(default=None, ge=0.5, le=0.60)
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


def config_out(cfg: AppConfig) -> dict:
    return cfg.model_dump(exclude={"id"})


# ---------------------------- config ----------------------------


@api_router.get("/config")
async def get_config_route():
    cfg = await engine.get_config()
    return config_out(cfg)


@api_router.put("/config")
async def update_config_route(patch: ConfigUpdate):
    cfg = await engine.get_config()
    old_tf, old_mode, old_exp = cfg.timeframe, cfg.account_mode, cfg.expiry_minutes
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
        engine.start_training(cfg.pairs, cfg.timeframe)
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
    await engine.save_config(cfg)
    # treina modelos para os pares OTC selecionados (feed exclusivo da corretora)
    otc_selected = [p for p in cfg.pairs if p.endswith("-OTC")]
    if otc_selected:
        have = await dbx.db.neural_models.count_documents(
            {"key": {"$in": [f"{p}_{cfg.timeframe}" for p in otc_selected]}, "version": neural.MODEL_VERSION}
        )
        if have < len(otc_selected):
            engine.start_training(otc_selected, cfg.timeframe)
    return {"connected": True, "balance": balance, "mode": payload.mode}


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
    return {
        "connected": connected,
        "broker": "iqoption" if connected else "simulado",
        "email": broker_manager.email or cfg.broker_email,
        "mode": cfg.account_mode,
        "balance": balance,
        "simulated_balance": await engine.simulated_balance(cfg),
        "last_error": broker_manager.last_error,
    }


# ---------------------------- mercado ----------------------------


@api_router.get("/market/quotes")
async def market_quotes():
    cfg = await engine.get_config()
    return await market.quotes(cfg.pairs)


@api_router.get("/market/candles")
async def market_candles(
    pair: str = Query(...),
    timeframe: str = Query("5m"),
    limit: int = Query(48, ge=10, le=120),
):
    if pair not in market.VALID_PAIRS:
        raise HTTPException(400, "Par inválido")
    if timeframe not in market.TIMEFRAMES:
        raise HTTPException(400, "Período inválido")
    try:
        if pair in market.OTC_PAIRS:
            size = market.TF_MINUTES[timeframe] * 60
            df = await broker_manager.candles(pair, count=max(limit + 1, 60), size=size, include_forming=True)
        else:
            df = await market.get_live_candles(pair, timeframe)
    except (BrokerError, RuntimeError) as exc:
        raise HTTPException(503, str(exc))
    except Exception as exc:
        logger.warning("candles %s %s: %s", pair, timeframe, exc)
        raise HTTPException(503, "Dados de velas indisponíveis")

    return [
        {
            "time": timestamp.isoformat(),
            "open": float(row["Open"]),
            "high": float(row["High"]),
            "low": float(row["Low"]),
            "close": float(row["Close"]),
        }
        for timestamp, row in df.tail(limit).iterrows()
    ]


# ---------------------------- sinais ----------------------------


@api_router.get("/signals")
async def list_signals(limit: int = Query(50, ge=1, le=200)):
    return await dbx.db.signals.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit).to_list(limit)


async def _execute(pair: str, direction: str, signal_id: Optional[str] = None) -> dict:
    if pair not in market.VALID_PAIRS:
        raise HTTPException(400, "Par inválido")
    if direction not in ("CALL", "PUT"):
        raise HTTPException(400, "Direção inválida")
    if pair.endswith("-OTC") and not broker_manager.connected:
        raise HTTPException(409, "Pares OTC requerem conexão com a corretora (Ajustes → Corretora)")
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
    return {
        "trade_id": trade.trade_id,
        "broker": trade.broker,
        "mode": trade.mode,
        "amount": trade.amount,
        "order_id": trade.order_id,
    }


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
        if datetime.now(timezone.utc) > exp:
            raise HTTPException(409, "Janela de entrada encerrada — a vela já começou; aguarde a próxima")
    result = await _execute(doc["pair"], doc["direction"], signal_id=signal_id)
    await dbx.db.signals.update_one(
        {"signal_id": signal_id},
        {
            "$set": {
                "status": "executed",
                "trade_id": result["trade_id"],
                "broker": result["broker"],
                "mode": result["mode"],
                "order_id": result["order_id"],
            }
        },
    )
    return result


# ---------------------------- operações ----------------------------


@api_router.post("/trades/manual")
async def manual_trade(payload: ManualTrade):
    return await _execute(payload.pair, payload.direction)


@api_router.get("/agents")
async def agents_status():
    import agents as agents_mod

    cfg = await engine.get_config()
    tf_sec = market.TF_MINUTES.get(cfg.timeframe, 5) * 60
    now = broker_manager.now()
    next_open = (now // tf_sec + 1) * tf_sec
    return {
        "agents": agents_mod.AGENTS,
        "scan": agents_mod.last_scan,
        "broker_time": now,
        "clock_source": "IQ Option" if broker_manager.connected else "servidor",
        "clock_offset_ms": round(broker_manager.clock_offset() * 1000),
        "next_candle_in": round(next_open - now, 1),
        "timeframe": cfg.timeframe,
        "entry_window_seconds": engine.ENTRY_WINDOW_SECONDS,
    }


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
async def list_trades(
    limit: int = Query(100, ge=1, le=300),
    status: Optional[str] = None,
    broker: Optional[str] = None,
):
    query = trade_query(status=status, broker=broker)
    return await dbx.db.trades.find(query, {"_id": 0}).sort("opened_at", DESCENDING).limit(limit).to_list(limit)


# ---------------------------- estatísticas ----------------------------


@api_router.get("/stats")
async def stats():
    cfg = await engine.get_config()
    settled = await dbx.db.trades.find(
        {"status": {"$in": ["won", "lost", "draw"]}}, {"_id": 0}
    ).sort("closed_at", DESCENDING).limit(200).to_list(200)

    wins = sum(1 for t in settled if t["status"] == "won")
    losses = sum(1 for t in settled if t["status"] == "lost")
    total = len(settled)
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

    return {
        "balance": balance,
        "simulated": not broker_manager.connected,
        "daily_pl": round(daily_pl, 2),
        "win_rate": (wins / (wins + losses)) if (wins + losses) else 0.0,
        "wins": wins,
        "losses": losses,
        "total": total,
        "open_trades": open_trades,
        "equity_curve": curve,
        "recent_trades": recent,
    }


# ---------------------------- rede neural ----------------------------


@api_router.post("/neural/train")
async def neural_train():
    cfg = await engine.get_config()
    started = engine.start_training(cfg.pairs, cfg.timeframe)
    if not started:
        return {"started": False, "message": engine._training["progress"]}
    return {"started": True, "message": "Treinamento iniciado"}


@api_router.get("/neural/status")
async def neural_status():
    models = (
        await dbx.db.neural_models.find({"version": neural.MODEL_VERSION}, {"_id": 0})
        .sort("trained_at", DESCENDING)
        .limit(50)
        .to_list(50)
    )
    return {"models": models, "training": engine._training["running"], "progress": engine._training["progress"]}

 # ---------------------------- AUTO-TRADE: EXECUTOR DOS AGENTES ----------------------------
# Sem isso os agentes só analisam e nunca entram

async def auto_trade_loop():
    """Consome sinais 'pending' dos agentes e executa sozinho."""
    await asyncio.sleep(0.5)  # olha o banco a cada meio segundo
    logger.info("AUTO-TRADE LOOP INICIADO - agentes vão executar sozinhos agora")

    while True:
        try:
            cfg = await engine.get_config()

            # 1. Se auto_trade desligado no painel, só espera
            if not cfg.auto_trade:
                await asyncio.sleep(0.5)  # olha o banco a cada meio segundo
                continue

            # 2. Busca sinais pendentes que ainda não expiraram
            now = datetime.now(timezone.utc)
            pending = await dbx.db.signals.find(
                {"status": "pending", "expires_at": {"$gt": now}}
            ).sort("created_at", ASCENDING).limit(5).to_list(5)

            for doc in pending:
                # 3. Trava de segurança: só entra se ainda está na janela da vela
                exp = doc.get("expires_at")
                if exp is not None and exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                
                # Se faltar menos de 3s para expirar, pula - não dá tempo de entrar
                if exp and (exp - now).total_seconds() < 3:
                    await dbx.db.signals.update_one(
                        {"signal_id": doc["signal_id"]},
                        {"$set": {"status": "expired"}}
                    )
                    continue

                # 4. Executa de verdade
                try:
                    result = await _execute(doc["pair"], doc["direction"], signal_id=doc["signal_id"])
                    await dbx.db.signals.update_one(
                        {"signal_id": doc["signal_id"]},
                        {"$set": {
                            "status": "executed",
                            "trade_id": result["trade_id"],
                            "broker": result["broker"],
                            "mode": result["mode"],
                            "order_id": result["order_id"],
                        }}
                    )
                    logger.info(f"AUTO-ENTRADA EXECUTADA: {doc['pair']} {doc['direction']} | trade={result['trade_id']}")
                except Exception as e:
                    # Se der erro de risco, não fica tentando em loop infinito
                    logger.warning(f"AUTO-ENTRADA FALHOU {doc['pair']} {doc['direction']}: {e}")
                    await dbx.db.signals.update_one(
                        {"signal_id": doc["signal_id"]},
                        {"$set": {"status": "failed", "error": str(e)}}
                    )

        except Exception as e:
            logger.error(f"Erro no auto_trade_loop: {e}")

        await asyncio.sleep(1)  # verifica a cada 1 segundo

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"]
)


@app.on_event("startup")
async def startup():
    asyncio.create_task(ensure_indexes())
    asyncio.create_task(broker_manager.restore_credentials())
    # asyncio.create_task(auto_trade_loop())  # <-- COMENTA COM # PARA TESTAR
    engine.start(app)


@app.on_event("shutdown")
async def shutdown():
    engine.stop(app)
    with suppress(Exception):
        await broker_manager.disconnect(clear_credentials=False)
    dbx.client.close()

