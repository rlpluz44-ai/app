import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import requests
from pymongo import MongoClient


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


@pytest.fixture(scope="module")
def session():
    return requests.Session()


@pytest.fixture(scope="module")
def database():
    client = MongoClient(_env("MONGO_URL"))
    yield client[_env("DB_NAME")]
    client.close()


@pytest.mark.parametrize(
    "path",
    [
        "/api/health",
        "/api/",
        "/api/config",
        "/api/stats",
        "/api/neural/status",
        "/api/neural/scan",
        "/api/signals",
        "/api/trades",
        "/api/broker/status",
        "/api/market/quotes",
    ],
)
def test_core_routes_respond(session, path):
    response = session.get(f"{BASE_URL}{path}", timeout=60)
    assert response.status_code == 200, f"{path} -> {response.status_code} {response.text[:200]}"
    assert response.json() is not None


def test_legacy_agents_route_is_removed(session):
    response = session.get(f"{BASE_URL}/api/agents", timeout=30)
    assert response.status_code == 404


def test_neural_scan_reports_only_model_decisions(session):
    data = session.get(f"{BASE_URL}/api/neural/scan", timeout=30).json()
    assert "scan" in data
    assert data["entry_window_seconds"] == 12
    assert data["max_entries_per_candle"] == 1
    assert 0 <= data["next_candle_in"] <= 900
    assert "agents" not in data
    assert isinstance(data["scan"]["pairs"], list)
    for pair in data["scan"]["pairs"]:
        assert {"pair", "direction", "confidence", "decisao"} <= pair.keys()
        assert "agentes" not in pair


def test_scan_is_recorded_at_candle_open(session):
    data = session.get(f"{BASE_URL}/api/neural/scan", timeout=30).json()
    scan = data["scan"]
    if not scan["candle_at"]:
        pytest.skip("nenhuma varredura registrada ainda")
    candle = datetime.fromisoformat(scan["candle_at"])
    recorded_at = datetime.fromisoformat(scan["at"])
    timeframe_seconds = int(re.fullmatch(r"(\d+)m", data["timeframe"]).group(1)) * 60
    assert int(candle.timestamp()) % timeframe_seconds == 0
    delay = (recorded_at - candle).total_seconds()
    assert 0 <= delay <= data["entry_window_seconds"], f"scan completed after {delay}s"


def test_execute_expired_signal_is_rejected(session, database):
    signal_id = f"TEST_{uuid.uuid4()}"
    now = datetime.now(timezone.utc)
    database.signals.insert_one(
        {
            "signal_id": signal_id,
            "pair": "EURUSD-OTC",
            "direction": "CALL",
            "confidence": 0.7,
            "price": 1.0,
            "candle_at": now - timedelta(minutes=5),
            "indicators": {},
            "status": "pending",
            "created_at": now - timedelta(minutes=5),
            "expires_at": now - timedelta(minutes=4),
        }
    )
    try:
        response = session.post(f"{BASE_URL}/api/signals/{signal_id}/execute", timeout=30)
        assert response.status_code == 409, response.text
        assert "Janela de entrada encerrada" in response.json()["detail"]
        assert database.trades.count_documents({"signal_id": signal_id}) == 0
    finally:
        database.signals.delete_one({"signal_id": signal_id})


def test_execute_unknown_signal_is_rejected(session):
    response = session.post(f"{BASE_URL}/api/signals/TEST_missing_{uuid.uuid4()}/execute", timeout=30)
    assert response.status_code == 404
