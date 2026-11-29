# Iteração 5: relógio da corretora (IQ Option) em GET /api/agents e alinhamento da varredura na abertura da vela
import os
import time
from datetime import datetime

import pytest
import requests

BASE_URL = (os.environ.get("EXPO_PUBLIC_BACKEND_URL") or os.environ.get("EXPO_BACKEND_URL")).rstrip("/")


@pytest.fixture(scope="module")
def api():
    s = requests.Session()
    return s


def get_agents(api):
    t0 = time.time()
    r = api.get(f"{BASE_URL}/api/agents", timeout=20)
    t1 = time.time()
    assert r.status_code == 200
    return r.json(), (t0 + t1) / 2


# Relógio: campos e coerência
class TestBrokerClock:
    def test_fields_present(self, api):
        d, _ = get_agents(api)
        for k in ("broker_time", "clock_source", "clock_offset_ms", "next_candle_in", "timeframe", "entry_window_seconds", "agents", "scan"):
            assert k in d, k
        assert isinstance(d["broker_time"], (int, float))
        assert d["entry_window_seconds"] == 12
        assert len(d["agents"]) == 7

    def test_clock_source_iq_option_when_connected(self, api):
        st = api.get(f"{BASE_URL}/api/broker/status", timeout=20).json()
        d, _ = get_agents(api)
        if st.get("connected"):
            assert d["clock_source"] == "IQ Option"
        else:
            assert d["clock_source"] == "servidor"

    def test_offset_bounded_and_consistent(self, api):
        d, local_mid = get_agents(api)
        assert abs(d["clock_offset_ms"]) < 300000
        # broker_time deve ser ≈ hora local + offset (tolerância por latência de rede)
        assert abs((d["broker_time"] - local_mid) * 1000 - d["clock_offset_ms"]) < 3000

    def test_next_candle_coherent(self, api):
        d, _ = get_agents(api)
        tf = {"1m": 60, "5m": 300, "15m": 900}[d["timeframe"]]
        assert 0 < d["next_candle_in"] <= tf
        expected = tf - (d["broker_time"] % tf)
        assert abs(expected - d["next_candle_in"]) < 0.2

    def test_offset_stable_across_calls(self, api):
        offs = []
        for _ in range(5):
            d, _ = get_agents(api)
            offs.append(d["clock_offset_ms"])
            time.sleep(1)
        print("offsets ms:", offs)
        assert max(offs) - min(offs) < 2000


# Varredura alinhada à abertura da vela (no horário da corretora)
class TestScanAlignment:
    def test_scan_at_candle_open(self, api):
        d, _ = get_agents(api)
        tf = {"1m": 60, "5m": 300, "15m": 900}[d["timeframe"]]
        wait = d["next_candle_in"]
        if wait > 250:
            pytest.skip(f"próxima vela muito distante ({wait}s)")
        expected_open = (d["broker_time"] // tf + 1) * tf
        time.sleep(wait + 1)
        scan = None
        for _ in range(30):
            d2, _ = get_agents(api)
            scan = d2["scan"]
            if scan.get("candle_at") and datetime.fromisoformat(scan["candle_at"]).timestamp() == expected_open:
                break
            time.sleep(2)
        print("scan:", {k: scan.get(k) for k in ("at", "candle_at", "best", "note")}, "pairs:", len(scan.get("pairs") or []))
        assert scan.get("candle_at"), "nenhuma varredura registrada"
        candle_ts = datetime.fromisoformat(scan["candle_at"]).timestamp()
        assert candle_ts == expected_open
        assert candle_ts % tf == 0
        at_ts = datetime.fromisoformat(scan["at"]).timestamp()
        delay = at_ts - candle_ts
        print(f"scan.at - candle_at = {delay:.2f}s")
        assert 0 <= delay < 15
        assert len(scan["pairs"]) > 0
        for p in scan["pairs"]:
            assert "decisao" in p
