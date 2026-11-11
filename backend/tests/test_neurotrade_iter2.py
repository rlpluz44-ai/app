# NeuroTrade AI - iteration 2 regression tests (config, schedule, OTC, trades, neural, stats)
import os
import pytest
import requests

def _base():
    url = os.environ.get("EXPO_PUBLIC_BACKEND_URL") or os.environ.get("EXPO_BACKEND_URL")
    if not url:
        with open("/app/frontend/.env") as f:
            for line in f:
                if line.startswith("EXPO_PUBLIC_BACKEND_URL="):
                    url = line.split("=", 1)[1].strip()
    return url.rstrip("/")

BASE_URL = _base()
RESTORE_KEYS = ["bankroll", "stake", "max_daily_loss", "daily_profit_target", "soros_enabled",
                "schedule", "schedule_enabled", "pairs"]


@pytest.fixture(scope="module")
def s():
    return requests.Session()


@pytest.fixture(scope="module", autouse=True)
def restore_config(s):
    orig = s.get(f"{BASE_URL}/api/config").json()
    yield orig
    payload = {k: orig[k] for k in RESTORE_KEYS if k in orig}
    r = s.put(f"{BASE_URL}/api/config", json=payload)
    print("RESTORE", r.status_code)
    after = s.get(f"{BASE_URL}/api/config").json()
    for k in payload:
        if after.get(k) != orig[k]:
            print(f"WARNING restore mismatch {k}: {after.get(k)} != {orig[k]}")


# --- health
def test_root(s):
    r = s.get(f"{BASE_URL}/api/")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_health(s):
    assert s.get(f"{BASE_URL}/api/health").status_code == 200


# --- config limits
def test_config_limits(s):
    r = s.put(f"{BASE_URL}/api/config", json={"bankroll": 200, "stake": 5, "max_daily_loss": 40})
    assert r.status_code == 200, r.text
    d = s.get(f"{BASE_URL}/api/config").json()
    assert d["bankroll"] == 200 and d["max_daily_loss"] == 40


def test_profit_target_soros(s):
    r = s.put(f"{BASE_URL}/api/config", json={"daily_profit_target": 30, "soros_enabled": True})
    assert r.status_code == 200, r.text
    d = s.get(f"{BASE_URL}/api/config").json()
    assert d["daily_profit_target"] == 30 and d["soros_enabled"] is True


def test_profit_target_negative(s):
    assert s.put(f"{BASE_URL}/api/config", json={"daily_profit_target": -5}).status_code == 422


# --- schedule
def test_schedule_valid_persist(s):
    sched = [{"start": "09:30", "end": "11:00"}, {"start": "14:00", "end": "18:00"}]
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": sched})
    assert r.status_code == 200, r.text
    d = s.get(f"{BASE_URL}/api/config").json()
    assert d["schedule"] == sched, f"schedule not persisted: {d['schedule']}"


def test_schedule_bad_hour(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": [{"start": "25:00", "end": "26:00"}]})
    assert r.status_code == 400, f"{r.status_code} {r.text[:200]}"


def test_schedule_start_after_end(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule": [{"start": "18:00", "end": "14:00"}]})
    assert r.status_code == 400, f"{r.status_code} {r.text[:200]}"


def test_schedule_enabled_toggle(s):
    r = s.put(f"{BASE_URL}/api/config", json={"schedule_enabled": False})
    assert r.status_code == 200
    d = s.get(f"{BASE_URL}/api/config").json()
    assert d["schedule_enabled"] is False, "schedule_enabled not persisted"


# --- pairs
def test_pairs_otc_and_invalid_filtered(s):
    r = s.put(f"{BASE_URL}/api/config", json={"pairs": ["EURUSD", "EURUSD-OTC", "XXXUSD"]})
    assert r.status_code == 200, r.text
    assert s.get(f"{BASE_URL}/api/config").json()["pairs"] == ["EURUSD", "EURUSD-OTC"]


def test_pairs_only_invalid(s):
    assert s.put(f"{BASE_URL}/api/config", json={"pairs": ["XXXUSD"]}).status_code == 400


# --- trades
def test_manual_otc_without_broker(s):
    r = s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD-OTC", "direction": "CALL"})
    assert r.status_code in (400, 502), r.text
    if r.status_code == 400:
        pytest.skip(f"blocked by risk limit: {r.text}")
    # NOTE: via public ingress a 502 body is replaced by Cloudflare HTML -> message lost (known bug)
    assert "Pares OTC requerem conexão com a corretora" in r.text, "502 body replaced by proxy HTML"


def test_manual_invalid_direction(s):
    assert s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "UP"}).status_code == 400


def test_manual_sim_trade(s):
    r = s.post(f"{BASE_URL}/api/trades/manual", json={"pair": "EURUSD", "direction": "CALL"})
    if r.status_code == 400:
        pytest.skip(f"risk limit: {r.text}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["broker"] == "simulated" and d["amount"] > 0
    trades = s.get(f"{BASE_URL}/api/trades?limit=5").json()
    t = next(t for t in trades if t["trade_id"] == d["trade_id"])
    assert t["status"] == "open" and t["pair"] == "EURUSD"


# --- neural / stats
def test_neural_status_v2(s):
    d = s.get(f"{BASE_URL}/api/neural/status").json()
    v2 = [m for m in d["models"] if m.get("version") == 2]
    assert v2, "no version=2 models"
    for m in v2:
        for k in ("selective_accuracy", "coverage", "threshold", "selective_samples"):
            assert k in m, f"{m.get('key')} missing {k}"


def test_stats(s):
    d = s.get(f"{BASE_URL}/api/stats").json()
    for k in ("balance", "daily_pl", "win_rate", "open_trades", "recent_trades"):
        assert k in d
    assert isinstance(d["open_trades"], int)
