# NeuroTrade AI - iteration 4: Agon fix (routes restored), /api/agents, candle-open entry, retracement agent, 409 window
import asyncio
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
import requests
from pymongo import MongoClient

sys.path.insert(0, "/app/backend")


def _base():
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("EXPO_PUBLIC_BACKEND_URL="):
                return line.split("=", 1)[1].strip().strip('"').rstrip("/")
    raise RuntimeError("EXPO_PUBLIC_BACKEND_URL missing")


def _env(key):
    with open("/app/backend/.env") as f:
        for line in f:
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"')
    raise RuntimeError(key)


BASE_URL = _base()
AGENT_IDS = ["retracao", "tendencia", "momentum", "bandas", "pano_seta", "neural", "volatilidade"]


@pytest.fixture(scope="module")
def s():
    return requests.Session()


@pytest.fixture(scope="module")
def mdb():
    c = MongoClient(_env("MONGO_URL"))
    yield c[_env("DB_NAME")]
    c.close()


# ---- Agon fix: all core routes respond 200 ----
@pytest.mark.parametrize("path", ["/api/health", "/api/", "/api/config", "/api/stats", "/api/neural/status",
                                  "/api/signals", "/api/trades", "/api/broker/status", "/api/market/quotes",
                                  "/api/agents"])
def test_routes_200(s, path):
    r = s.get(f"{BASE_URL}{path}", timeout=60)
    assert r.status_code == 200, f"{path} -> {r.status_code} {r.text[:200]}"
    assert r.json() is not None


def test_no_nameerror_after_last_start():
    lines = open("/var/log/supervisor/backend.err.log", errors="ignore").read().splitlines()
    starts = [i for i, l in enumerate(lines) if "Started server process" in l]
    tail = lines[starts[-1]:] if starts else lines
    assert not any("NameError" in l or "analisar_agon" in l for l in tail)


def test_server_has_no_stray_agon_lines():
    src = open("/app/backend/server.py").read()
    assert "analisar_agon" not in src
    assert "app.include_router(api_router)" in src


# ---- /api/agents structure ----
def test_agents_structure(s):
    d = s.get(f"{BASE_URL}/api/agents", timeout=30).json()
    ids = [a["id"] for a in d["agents"]]
    assert ids == AGENT_IDS
    for a in d["agents"]:
        assert isinstance(a["nome"], str) and a["nome"]
        assert isinstance(a["descricao"], str) and a["descricao"]
        assert isinstance(a["peso"], (int, float))
    assert d["entry_window_seconds"] == 12
    assert 0 <= d["next_candle_in"] <= 300
    for k in ("at", "candle_at", "note", "best", "pairs"):
        assert k in d["scan"]
    assert isinstance(d["scan"]["pairs"], list)


def test_scan_runs_at_candle_open(s):
    d = s.get(f"{BASE_URL}/api/agents", timeout=30).json()
    scan = d["scan"]
    if not scan["candle_at"]:
        pytest.skip("nenhuma varredura ainda (aguardando primeira vela)")
    candle = datetime.fromisoformat(scan["candle_at"])
    at = datetime.fromisoformat(scan["at"])
    assert int(candle.timestamp()) % 300 == 0, scan["candle_at"]
    delay = (at - candle).total_seconds()
    assert 0 <= delay <= 30, f"scan finished {delay}s after open"
    for p in scan["pairs"]:
        for k in ("pair", "direction", "decisao", "agentes"):
            assert k in p


# ---- entry window 409 / 404 / 400 ----
def test_execute_expired_signal_409(s, mdb):
    sid = "TEST_" + str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    mdb.signals.insert_one({"signal_id": sid, "pair": "EURUSD-OTC", "direction": "CALL", "confidence": 0.7,
                            "price": 1.0, "candle_at": now - timedelta(minutes=5), "indicators": {},
                            "status": "pending", "created_at": now - timedelta(minutes=5),
                            "expires_at": now - timedelta(minutes=4)})
    try:
        r = s.post(f"{BASE_URL}/api/signals/{sid}/execute", timeout=30)
        assert r.status_code == 409, r.text
        assert "Janela de entrada encerrada" in r.json()["detail"]
        assert mdb.trades.count_documents({"signal_id": sid}) == 0
    finally:
        mdb.signals.delete_one({"signal_id": sid})


def test_execute_unknown_signal_404(s):
    r = s.post(f"{BASE_URL}/api/signals/TEST_nao_existe_{uuid.uuid4()}/execute", timeout=30)
    assert r.status_code == 404


def test_execute_non_pending_signal_400(s, mdb):
    sid = "TEST_" + str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    mdb.signals.insert_one({"signal_id": sid, "pair": "EURUSD-OTC", "direction": "PUT", "confidence": 0.7,
                            "price": 1.0, "indicators": {}, "status": "expired", "created_at": now,
                            "expires_at": now + timedelta(minutes=5)})
    try:
        r = s.post(f"{BASE_URL}/api/signals/{sid}/execute", timeout=30)
        assert r.status_code == 400, r.text
    finally:
        mdb.signals.delete_one({"signal_id": sid})


# ---- unit: retracement agent ----
def _df(last_two):
    """28 flat-ish rising candles + impulse + retrace."""
    rows = []
    price = 1.0000
    for _ in range(40):
        rows.append((price, price + 0.0004, price - 0.0001, price + 0.0003))
        price += 0.0003
    rows.extend(last_two(price))
    idx = pd.date_range(end=pd.Timestamp.utcnow().floor("5min"), periods=len(rows), freq="5min")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)


def test_retracao_call_valid():
    import agents
    df = _df(lambda p: [(p, p + 0.0021, p - 0.0001, p + 0.0020),                 # impulse up body 20
                        (p + 0.0020, p + 0.0021, p + 0.0009, p + 0.0010)])       # retrace 50%
    v = agents.agent_retracao(df)
    assert v["voto"] == "CALL", v


def test_retracao_rejects_deep_retrace():
    import agents
    df = _df(lambda p: [(p, p + 0.0021, p - 0.0001, p + 0.0020),
                        (p + 0.0020, p + 0.0021, p + 0.0002, p + 0.0003)])       # 85% retrace
    assert agents.agent_retracao(df)["voto"] is None


def test_retracao_rejects_shallow_retrace():
    import agents
    df = _df(lambda p: [(p, p + 0.0021, p - 0.0001, p + 0.0020),
                        (p + 0.0020, p + 0.0021, p + 0.0016, p + 0.0018)])       # 10% retrace
    assert agents.agent_retracao(df)["voto"] is None


def test_retracao_rejects_weak_impulse():
    import agents
    df = _df(lambda p: [(p, p + 0.0030, p - 0.0030, p + 0.0005),                 # body < 50% range
                        (p + 0.0005, p + 0.0006, p + 0.0001, p + 0.0002)])
    assert agents.agent_retracao(df)["voto"] is None


# ---- unit: coordinator rules ----
def _patch(monkeypatch, agents, votes, veto=False):
    import market
    monkeypatch.setattr(market, "latest_snapshot", lambda df, tf: {"features": {}, "price": 1.0, "indicators": {}})
    monkeypatch.setattr(agents, "agent_retracao", lambda df: votes["retracao"])
    for k in ("tendencia", "momentum", "bandas", "pano_seta"):
        monkeypatch.setattr(agents, f"agent_{k}", (lambda v: (lambda df, f: v))(votes[k]))

    async def _n(pair, cfg, df):
        return votes["neural"]
    monkeypatch.setattr(agents, "agent_neural", _n)
    monkeypatch.setattr(agents, "agent_volatilidade", lambda f: {"veto": veto, "motivo": "x"})


class _Cfg:
    timeframe = "5m"


def _v(d, f=0.9):
    return {"voto": d, "forca": f, "motivo": "t"}


def test_coordinator_requires_two_confirmations(monkeypatch):
    import agents
    votes = {"retracao": _v("CALL"), "tendencia": _v("CALL"), "momentum": _v(None, 0), "bandas": _v(None, 0),
             "pano_seta": _v(None, 0), "neural": _v(None, 0)}
    _patch(monkeypatch, agents, votes)
    r = asyncio.run(agents.analyze_pair("EURUSD", _Cfg(), None))
    assert r["direction"] is None and "sem confirmação" in r["decisao"]
    votes["momentum"] = _v("CALL")
    _patch(monkeypatch, agents, votes)
    r = asyncio.run(agents.analyze_pair("EURUSD", _Cfg(), None))
    assert r["direction"] == "CALL" and r["decisao"].startswith("ENTRADA"), r["decisao"]


def test_coordinator_volatility_veto(monkeypatch):
    import agents
    votes = {k: _v("PUT") for k in ("retracao", "tendencia", "momentum", "bandas", "pano_seta", "neural")}
    _patch(monkeypatch, agents, votes, veto=True)
    r = asyncio.run(agents.analyze_pair("EURUSD", _Cfg(), None))
    assert r["direction"] is None and r["decisao"].startswith("vetado")


def test_coordinator_needs_retracement_trigger(monkeypatch):
    import agents
    votes = {k: _v("CALL") for k in ("tendencia", "momentum", "bandas", "pano_seta", "neural")}
    votes["retracao"] = _v(None, 0)
    _patch(monkeypatch, agents, votes)
    r = asyncio.run(agents.analyze_pair("EURUSD", _Cfg(), None))
    assert r["direction"] is None and r["decisao"] == "aguardando retração"
