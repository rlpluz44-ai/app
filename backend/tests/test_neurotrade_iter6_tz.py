# Iteration 6: timezone-aware datetimes in API responses + read-only regression (no trades/config changes)
import os
import re
from datetime import datetime

import pytest
import requests

BASE_URL = os.environ.get("EXPO_PUBLIC_BACKEND_URL", "").rstrip("/")
TZ_RE = re.compile(r"([zZ]|[+-]\d{2}:\d{2})$")
DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


@pytest.fixture(scope="module")
def s():
    if not BASE_URL:
        pytest.skip("EXPO_PUBLIC_BACKEND_URL not set")
    return requests.Session()


def _walk_dates(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_dates(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_dates(v, f"{path}[{i}]")
    elif isinstance(obj, str) and DT_RE.match(obj):
        yield path, obj


def _assert_all_aware(data):
    naive = [(p, v) for p, v in _walk_dates(data) if not TZ_RE.search(v)]
    assert not naive, f"naive datetimes: {naive[:5]}"


# Trades/signals/stats: every datetime must carry a timezone
@pytest.mark.parametrize("ep", ["trades", "signals", "stats", "neural/status", "neural/scan", "config"])
def test_endpoint_200_and_tz_aware(s, ep):
    r = s.get(f"{BASE_URL}/api/{ep}", timeout=30)
    assert r.status_code == 200, r.text[:300]
    _assert_all_aware(r.json())


def test_trades_have_aware_opened_at(s):
    trades = s.get(f"{BASE_URL}/api/trades", timeout=30).json()
    assert isinstance(trades, list)
    if not trades:
        pytest.skip("no trades")
    for t in trades[:20]:
        assert t["opened_at"].endswith("+00:00")
        assert datetime.fromisoformat(t["opened_at"]).utcoffset().total_seconds() == 0


def test_stats_structure(s):
    d = s.get(f"{BASE_URL}/api/stats", timeout=30).json()
    for k in ("balance", "win_rate", "wins", "losses", "total", "equity_curve", "recent_trades"):
        assert k in d
    assert isinstance(d["equity_curve"], list)


def test_neural_scan_broker_time(s):
    d = s.get(f"{BASE_URL}/api/neural/scan", timeout=30).json()
    assert isinstance(d.get("broker_time"), (int, float))
    assert "scan" in d and "pairs" in d["scan"]
    import time
    assert abs(d["broker_time"] - time.time()) < 120


def test_no_mongo_id(s):
    for ep in ("trades", "signals", "stats"):
        assert '"_id"' not in s.get(f"{BASE_URL}/api/{ep}", timeout=30).text
