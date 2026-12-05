import os
import time

import pytest
import requests


BASE_URL = os.environ.get("EXPO_PUBLIC_BACKEND_URL") or os.environ.get("EXPO_BACKEND_URL")
if BASE_URL:
    BASE_URL = BASE_URL.rstrip("/")


@pytest.fixture(scope="module")
def client():
    if not BASE_URL:
        pytest.fail("EXPO_PUBLIC_BACKEND_URL/EXPO_BACKEND_URL não configurada")
    return requests.Session()


def test_health_config_neural_broker(client):
    assert client.get(f"{BASE_URL}/health", timeout=20).json()["status"] == "ok"
    cfg = client.get(f"{BASE_URL}/api/config", timeout=20)
    assert cfg.status_code == 200
    data = cfg.json()
    assert data["auto_trade"] is True
    assert data["bankroll"] == 200
    assert data["stake"] == 10
    assert len(data["pairs"]) == 8
    neural = client.get(f"{BASE_URL}/api/neural/status", timeout=20)
    assert neural.status_code == 200
    assert len(neural.json()["models"]) == 8
    assert neural.json()["training"] is False
    broker = client.get(f"{BASE_URL}/api/broker/status", timeout=20).json()
    assert broker["connected"] is False and broker["broker"] == "simulado"
    assert isinstance(broker["simulated_balance"], (float, int))


def test_config_validation_and_restore(client):
    response = client.put(f"{BASE_URL}/api/config", json={"stake": 5}, timeout=20)
    assert response.status_code == 200 and response.json()["stake"] == 5
    rejected = client.put(f"{BASE_URL}/api/config", json={"min_confidence": 0.8}, timeout=20)
    assert rejected.status_code == 422


def test_market_quotes_and_collections(client):
    quotes = client.get(f"{BASE_URL}/api/market/quotes", timeout=90)
    assert quotes.status_code == 200
    assert len(quotes.json()) == 8
    assert all(v["price"] is not None and "fresh" in v for v in quotes.json().values())
    for path in ("/api/signals?limit=5", "/api/trades?limit=5"):
        response = client.get(f"{BASE_URL}{path}", timeout=20)
        assert response.status_code == 200
        assert all("_id" not in item for item in response.json())


def test_trade_lifecycle_and_stats(client):
    response = client.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "CALL"}, timeout=90)
    assert response.status_code == 200
    trade_id = response.json()["trade_id"]
    assert response.json()["broker"] == "simulated" and response.json()["amount"] == 5
    assert client.post(f"{BASE_URL}/api/trades/manual", json={"pair": "XXXUSD", "direction": "CALL"}, timeout=20).status_code == 400
    assert client.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "BAD"}, timeout=20).status_code in (400, 422)
    time.sleep(95)
    trades = client.get(f"{BASE_URL}/api/trades?limit=5", timeout=20).json()
    row = next(item for item in trades if item["trade_id"] == trade_id)
    assert row["status"] in ("won", "lost", "draw")
    stats = client.get(f"{BASE_URL}/api/stats", timeout=20).json()
    assert isinstance(stats["equity_curve"], list) and isinstance(stats["recent_trades"], list)
    assert len(stats["recent_trades"]) <= 6


def test_train_and_fake_broker(client):
    train = client.post(f"{BASE_URL}/api/neural/train", timeout=20)
    assert train.status_code == 200 and isinstance(train.json()["started"], bool)
    broker = client.post(f"{BASE_URL}/api/broker/connect", json={"email": "TEST_fake@example.com", "password": "TEST_bad", "mode": "PRACTICE"}, timeout=60)
    assert broker.status_code in (409, 401)