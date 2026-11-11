# NeuroTrade AI - iteration 3 regression tests (schedule persist/validation, 4xx errors, risk, neural v3, stats)
import time
import pytest
import requests


def _base():
    with open("/app/frontend/.env") as f:
        for line in f:
            if line.startswith("EXPO_PUBLIC_BACKEND_URL="):
                return line.split("=", 1)[1].strip().strip('"').rstrip("/")
    raise RuntimeError("EXPO_PUBLIC_BACKEND_URL missing")


BASE_URL = _base()
DEFAULT_SCHEDULE = [{"start": "09:00", "end": "11:00"}, {"start": "14:00", "end": "18:00"},
                    {"start": "20:00", "end": "22:00"}]
RESTORE_KEYS = ["bankroll", "stake", "max_daily_loss", "daily_profit_target", "soros_enabled", "pairs", "auto_trade"]
CREATED_TRADES = []


@pytest.fixture(scope="module")
def s():
    return requests.Session()


@pytest.fixture(scope="module", autouse=True)
def restore_config(s):
    orig = s.get(f"{BASE_URL}/api/config").json()
    yield orig
    payload = {k: orig[k] for k in RESTORE_KEYS if k in orig}
    payload["schedule"] = DEFAULT_SCHEDULE
    payload["schedule_enabled"] = True
    r = s.put(f"{BASE_URL}/api/config", json=payload)
    print("RESTORE", r.status_code)
    print("CREATED_TRADES", CREATED_TRADES)


# --- health
def test_root_and_health(s):
    r = s.get(f"{BASE_URL}/api/")
    assert r.status_code == 200 and r.json()["app"] == "NeuroTrade AI"
    r = s.get(f"{BASE_URL}/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


# --- bug #1 schedule persistence + validation
def test_schedule_persist(s):
    new = [{"start": "08:30", "end": "10:45"}, {"start": "13:00", "end": "17:00"}]
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": new})
    assert r.status_code == 200, r.text
    assert s.get(f"{BASE_URL}/api/config").json()["schedule"] == new


def test_schedule_bad_hour(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": [{"start": "25:00", "end": "26:00"}]})
    assert r.status_code == 400 and "HH:MM" in r.json()["detail"]


def test_schedule_start_after_end(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": [{"start": "18:00", "end": "14:00"}]})
    assert r.status_code == 400 and "antes do fim" in r.json()["detail"]
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": [{"start": "14:00", "end": "14:00"}]})
    assert r.status_code == 400


def test_schedule_empty_and_too_many(s):
    assert s.put(f"{BASE_URL}/api/config", json={"schedule": []}).status_code == 400
    six = [{"start": f"0{i}:00", "end": f"0{i}:30"} for i in range(6)]
    assert s.put(f"{BASE_URL}/api/config", json={"schedule": six}).status_code == 400


def test_schedule_enabled_toggle(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule_enabled": False})
    assert r.status_code == 200
    assert s.get(f"{BASE_URL}/api/config").json()["schedule_enabled"] is False
    r = s.put(f"{BASE_URL}/api/config", json={"schedule_enabled": True, "schedule": DEFAULT_SCHEDULE})
    cfg = s.get(f"{BASE_URL}/api/config").json()
    assert cfg["schedule_enabled"] is True and cfg["schedule"] == DEFAULT_SCHEDULE


# --- bug #2 4xx errors with message
def test_manual_otc_without_broker_409(s):
    r = s.put(f"{BASE_URL}/api/config", json={"bankroll": 500})
    assert r.status_code == 200
    r = s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD-OTC", "direction": "CALL"})
    assert r.status_code == 409, r.text
    assert "Pares OTC requerem conexão com a corretora" in r.json()["detail"]


def test_broker_connect_fake_409(s):
    r = s.post(f"{BASE_URL}/api/broker/connect",
               json={"email": "TEST_fake@example.com", "password": "wrongpass", "mode": "PRACTICE"}, timeout=60)
    print("connect", r.status_code, r.text[:200])
    assert r.status_code == 409
    assert isinstance(r.json().get("detail"), str) and len(r.json()["detail"]) > 3


def test_broker_connect_bad_mode(s):
    r = s.post(f"{BASE_URL}/api/broker/connect", json={"email": "a@b.c", "password": "x", "mode": "FOO"})
    assert r.status_code == 400


def test_manual_invalid(s):
    assert s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "XXX", "direction": "CALL"}).status_code == 400
    assert s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "UP"}).status_code == 400


# --- risk: insufficient simulated balance
def test_insufficient_sim_balance(s, restore_config):
    orig = restore_config
    s.put(f"{BASE_URL}/api/config", json={"bankroll": orig["bankroll"]})
    sim = s.get(f"{BASE_URL}/api/broker/status").json()["simulated_balance"]
    if sim >= orig["stake"]:
        pytest.skip(f"simulated balance {sim} >= stake")
    r = s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "CALL"})
    assert r.status_code == 400 and "saldo simulado insuficiente" in r.json()["detail"]


# --- simulated trade creation (1 trade)
def test_manual_sim_trade_create(s):
    s.put(f"{BASE_URL}/api/config", json={"bankroll": 500})
    r = s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "CALL"})
    print("sim trade", r.status_code, r.text[:200])
    if r.status_code == 400 and "Limite de risco" in r.text:
        pytest.skip(r.json()["detail"])
    assert r.status_code == 200, r.text
    d = r.json()
    CREATED_TRADES.append(d["trade_id"])
    assert d["broker"] == "simulated" and d["mode"] == "SIMULATED"
    trades = s.get(f"{BASE_URL}/api/trades?limit=10").json()
    t = next(t for t in trades if t["trade_id"] == d["trade_id"])
    assert t["status"] == "open" and t["pair"] == "EURUSD" and "_id" not in t


# --- bug #4 neural v3 / horizon
def test_neural_status_v3(s):
    d = s.get(f"{BASE_URL}/api/neural/status").json()
    assert d["models"], "no models"
    for m in d["models"]:
        assert m["version"] == 3 and m["horizon"] == 1, m
        assert 0 <= m["selective_accuracy"] <= 1 and 0 <= m["coverage"] <= 1


# --- stats win_rate excludes draws
def test_stats_win_rate(s):
    d = s.get(f"{BASE_URL}/api/stats").json()
    w, l = d["wins"], d["losses"]
    exp = w / (w + l) if (w + l) else 0.0
    assert abs(d["win_rate"] - exp) < 1e-9
    assert d["total"] >= w + l


def test_signals_no_mongo_id(s):
    r = s.get(f"{BASE_URL}/api/signals?limit=20")
    assert r.status_code == 200
    assert all("_id" not in x for x in r.json())
