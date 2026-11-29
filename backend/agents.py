"""Equipe de agentes que rastreiam cada par e votam na melhor entrada.

Cada agente analisa as velas FECHADAS e devolve um voto (CALL/PUT/None) com força 0..1.
O coordenador exige o gatilho de RETRAÇÃO + confirmação de outros agentes, aplica o veto
de volatilidade e escolhe o par com maior consenso. A entrada acontece na abertura da
vela seguinte (nunca no meio da vela).
"""

from datetime import datetime, timezone

import numpy as np

import market
import neural

AGENTS = [
    {"id": "retracao", "nome": "Agente Retração", "peso": 2.0,
     "descricao": "Gatilho: vela de impulso seguida de retração de 30–70% a favor da tendência"},
    {"id": "tendencia", "nome": "Agente Tendência", "peso": 1.5,
     "descricao": "EMAs 9/21/50 alinhadas e confirmação no gráfico de 15 min"},
    {"id": "momentum", "nome": "Agente Momentum", "peso": 1.0,
     "descricao": "MACD e RSI apontando na direção da entrada"},
    {"id": "bandas", "nome": "Agente Bandas", "peso": 1.0,
     "descricao": "STAR MILLION: rejeição nas bandas de Bollinger"},
    {"id": "pano_seta", "nome": "Agente Pano+Seta", "peso": 1.0,
     "descricao": "Setas roxas do SCRIPT PANO+SETA (cruzamento + EMA 200)"},
    {"id": "neural", "nome": "Agente Neural", "peso": 1.5,
     "descricao": "Ensemble de IA treinado no histórico do par"},
    {"id": "volatilidade", "nome": "Agente Volatilidade", "peso": 0.0,
     "descricao": "Veto: bloqueia mercado sem tendência (ADX baixo) ou volatilidade anormal"},
]
AGENT_BY_ID = {a["id"]: a for a in AGENTS}

MIN_CONFIRMATIONS = 2  # além do gatilho de retração
TOTAL_WEIGHT = sum(a["peso"] for a in AGENTS)

# último relatório de varredura (exibido no app)
last_scan: dict = {"at": None, "candle_at": None, "pairs": [], "best": None, "note": "aguardando a primeira vela"}


def _vote(direction, forca, motivo):
    return {"voto": direction, "forca": round(float(max(0.0, min(1.0, forca))), 2), "motivo": motivo}


def agent_retracao(df) -> dict:
    """Impulso (vela -2) + retração (vela -1) que devolve 30–70% do corpo sem anular o impulso."""
    if len(df) < 30:
        return _vote(None, 0, "velas insuficientes")
    o, c, h, lo = df["Open"], df["Close"], df["High"], df["Low"]
    ema21 = c.ewm(span=21, adjust=False).mean()
    avg_body = (c - o).abs().iloc[-16:-2].mean()
    io, ic, ih, il = float(o.iloc[-2]), float(c.iloc[-2]), float(h.iloc[-2]), float(lo.iloc[-2])
    ro, rc = float(o.iloc[-1]), float(c.iloc[-1])
    body = abs(ic - io)
    rng = ih - il
    if body == 0 or rng <= 0:
        return _vote(None, 0, "vela de impulso sem corpo")
    if body < rng * 0.5 or (avg_body and body < avg_body * 0.8):
        return _vote(None, 0, "impulso fraco")
    trend_up = rc > float(ema21.iloc[-1])
    if ic > io and rc < ro:  # impulso de alta + retração de baixa
        ratio = (ic - rc) / body
        if 0.3 <= ratio <= 0.7 and rc > io and trend_up:
            return _vote("CALL", 1 - abs(ratio - 0.5) * 2 * 0.5, f"retração de {ratio:.0%} no impulso de alta")
    if ic < io and rc > ro:  # impulso de baixa + retração de alta
        ratio = (rc - ic) / body
        if 0.3 <= ratio <= 0.7 and rc < io and not trend_up:
            return _vote("PUT", 1 - abs(ratio - 0.5) * 2 * 0.5, f"retração de {ratio:.0%} no impulso de baixa")
    return _vote(None, 0, "sem retração válida")


def agent_tendencia(df, feats) -> dict:
    c = df["Close"]
    e9, e21, e50 = (c.ewm(span=s, adjust=False).mean().iloc[-1] for s in (9, 21, 50))
    htf = neural._higher_tf_trend(df)
    if e9 > e21 > e50 and htf in ("CALL", None):
        return _vote("CALL", 0.8 + (0.2 if htf == "CALL" else 0), "EMAs alinhadas para alta" + (" + 15m" if htf else ""))
    if e9 < e21 < e50 and htf in ("PUT", None):
        return _vote("PUT", 0.8 + (0.2 if htf == "PUT" else 0), "EMAs alinhadas para baixa" + (" + 15m" if htf else ""))
    return _vote(None, 0, "tendência indefinida")


def agent_momentum(df, feats) -> dict:
    macd, rsi = feats["macd_hist"], feats["rsi"]
    if macd > 0 and 50 < rsi < 72:
        return _vote("CALL", min(1.0, (rsi - 50) / 20 + 0.4), f"MACD positivo, RSI {rsi:.0f}")
    if macd < 0 and 28 < rsi < 50:
        return _vote("PUT", min(1.0, (50 - rsi) / 20 + 0.4), f"MACD negativo, RSI {rsi:.0f}")
    return _vote(None, 0, f"momentum neutro (RSI {rsi:.0f})")


def agent_bandas(df, feats) -> dict:
    sig = market.star_million_signal(df)
    if sig:
        return _vote(sig["direction"], 0.9, "rejeição na banda (STAR MILLION)")
    return _vote(None, 0, "sem toque nas bandas")


def agent_pano_seta(df, feats) -> dict:
    sig = market.pano_seta_signal(df)
    if sig:
        return _vote(sig["direction"], 0.9, "seta roxa confirmada")
    return _vote(None, 0, "sem seta")


async def agent_neural(pair, cfg, df) -> dict:
    try:
        pred = await neural.predict(pair, cfg.timeframe, df=df, min_conf=0.5, aggressive=True)
    except Exception:
        pred = None
    if pred:
        return _vote(pred["direction"], (pred["confidence"] - 0.5) * 2 + 0.3, f"IA {pred['confidence']:.0%} de confiança")
    return _vote(None, 0, "IA sem convicção")


def agent_volatilidade(feats) -> dict:
    adx, atr_pct = feats["adx"], feats["atr_norm"] * 100
    if adx < neural.MIN_ADX:
        return {"veto": True, "motivo": f"ADX {adx:.0f} — mercado lateral"}
    if atr_pct > 0.6:
        return {"veto": True, "motivo": f"volatilidade anormal (ATR {atr_pct:.2f}%)"}
    return {"veto": False, "motivo": f"ADX {adx:.0f} · ATR {atr_pct:.3f}%"}


async def analyze_pair(pair: str, cfg, df) -> dict:
    """Roda todos os agentes em um par e devolve a decisão do coordenador."""
    snap = market.latest_snapshot(df, cfg.timeframe)
    report = {"pair": pair, "direction": None, "score": 0.0, "confidence": 0.0, "agentes": [], "decisao": ""}
    if not snap:
        report["decisao"] = "dados insuficientes"
        return report
    feats = snap["features"]
    votes = {
        "retracao": agent_retracao(df),
        "tendencia": agent_tendencia(df, feats),
        "momentum": agent_momentum(df, feats),
        "bandas": agent_bandas(df, feats),
        "pano_seta": agent_pano_seta(df, feats),
        "neural": await agent_neural(pair, cfg, df),
    }
    vol = agent_volatilidade(feats)
    for aid, v in votes.items():
        report["agentes"].append({"id": aid, "nome": AGENT_BY_ID[aid]["nome"], **v})
    report["agentes"].append({"id": "volatilidade", "nome": AGENT_BY_ID["volatilidade"]["nome"],
                              "voto": "VETO" if vol["veto"] else "OK", "forca": 0, "motivo": vol["motivo"]})

    trigger = votes["retracao"]["voto"]
    if vol["veto"]:
        report["decisao"] = "vetado: " + vol["motivo"]
        return report
    if trigger is None:
        report["decisao"] = "aguardando retração"
        return report

    agree = [aid for aid, v in votes.items() if aid != "retracao" and v["voto"] == trigger]
    oppose = [aid for aid, v in votes.items() if v["voto"] not in (None, trigger)]
    w_agree = sum(AGENT_BY_ID[a]["peso"] * votes[a]["forca"] for a in agree + ["retracao"])
    w_oppose = sum(AGENT_BY_ID[a]["peso"] * votes[a]["forca"] for a in oppose)
    score = w_agree - w_oppose
    report.update(direction=trigger, score=round(score, 3),
                  confidence=round(float(np.clip(0.5 + score / (2 * TOTAL_WEIGHT), 0.5, 0.99)), 4),
                  consenso=f"{len(agree) + 1}/6")
    if len(agree) < MIN_CONFIRMATIONS:
        report["decisao"] = f"retração sem confirmação ({len(agree)}/{MIN_CONFIRMATIONS} agentes)"
        report["direction"] = None
        return report
    if w_oppose >= w_agree / 2:
        report["decisao"] = "agentes divergentes"
        report["direction"] = None
        return report
    report["decisao"] = f"ENTRADA {trigger} — {len(agree) + 1} agentes de acordo"
    report["price"] = snap["price"]
    report["indicators"] = {**snap["indicators"], "origem": "AGENTES · RETRAÇÃO",
                            "consenso": report["consenso"], "score_agentes": report["score"]}
    return report


def record_scan(candle_open: datetime, reports: list[dict], best: dict | None, note: str = "") -> None:
    last_scan.update(
        at=datetime.now(timezone.utc).isoformat(),
        candle_at=candle_open.isoformat(),
        pairs=[{k: r.get(k) for k in ("pair", "direction", "score", "confidence", "consenso", "decisao", "agentes")}
               for r in sorted(reports, key=lambda r: r.get("score") or 0, reverse=True)],
        best=best["pair"] if best else None,
        note=note,
    )
