import asyncio
from pathlib import Path

import joblib
import numpy as np

import market

MODELS_DIR = Path(__file__).parent / "models"
MODEL_VERSION = 3
MIN_ADX = 18.0  # só opera com tendência minimamente definida
# ponto de equilíbrio com payout de 85% é ~54%; exigimos margem acima disso
ASSERTIVE_FLOOR = 0.56
MIN_SELECTIVE_SAMPLES = 30  # mínimo de entradas na calibração
MIN_TEST_SAMPLES = 20  # mínimo de entradas no teste final para o acerto valer
_pipeline_cache: dict[str, dict] = {}


def build_dataset(df, horizon: int = 1):
    ind = market.add_indicators(df)
    X = ind[market.FEATURES]
    future = df["Close"].shift(-horizon)
    y = (future > df["Close"]).astype(int)
    valid = future.notna() & X.notna().all(axis=1) & (future != df["Close"])
    return X[valid], y[valid]


def _filter_mask(X, p_up):
    """Mesmo filtro técnico usado ao vivo, vetorizado (para medir o acerto real)."""
    call = p_up >= 0.5
    votes_call = (X["ema9_diff"] > 0).astype(int) + (X["macd_hist"] > 0).astype(int) + (X["rsi"] > 50).astype(int)
    votes_put = (X["ema9_diff"] < 0).astype(int) + (X["macd_hist"] < 0).astype(int) + (X["rsi"] < 50).astype(int)
    votes = np.where(call, votes_call, votes_put)
    blocked_call = (X["rsi"] >= 75) | (X["stoch_k"] >= 85)
    blocked_put = (X["rsi"] <= 25) | (X["stoch_k"] <= 15)
    blocked = np.where(call, blocked_call, blocked_put)
    return (votes >= 2) & (~blocked) & (X["adx"].values >= MIN_ADX)


def _build_ensemble():
    from sklearn.ensemble import HistGradientBoostingClassifier, VotingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    mlp = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "mlp",
                MLPClassifier(
                    hidden_layer_sizes=(64, 32, 16),
                    activation="relu",
                    alpha=1e-3,
                    max_iter=400,
                    early_stopping=True,
                    validation_fraction=0.1,
                    random_state=42,
                ),
            ),
        ]
    )
    gb = HistGradientBoostingClassifier(
        max_iter=250, learning_rate=0.05, max_depth=4, l2_regularization=1.0, random_state=42
    )
    lr = Pipeline([("scaler", StandardScaler()), ("lr", LogisticRegression(max_iter=600, C=0.5))])
    return VotingClassifier([("rede_neural", mlp), ("gboost", gb), ("logistica", lr)], voting="soft")


def _train_sync(pair: str, timeframe: str, X, y, horizon: int) -> dict:
    # divisão cronológica em 3 partes: treino 60% · calibração 20% · teste 20%.
    # O limite é escolhido na calibração e o acerto é medido no teste (nunca visto).
    n = len(X)
    a, b = int(n * 0.6), int(n * 0.8)
    Xtr, ytr = X.iloc[:a], y.iloc[:a]
    Xca, yca = X.iloc[a:b], y.iloc[a:b]
    Xte, yte = X.iloc[b:], y.iloc[b:]

    model = _build_ensemble()
    model.fit(Xtr.values, ytr.values)

    def evaluate(Xs, ys):
        p_up = model.predict_proba(Xs.values)[:, 1]
        hit = (p_up >= 0.5).astype(int) == ys.values
        return np.maximum(p_up, 1 - p_up), hit, _filter_mask(Xs, p_up)

    conf_ca, hit_ca, mask_ca = evaluate(Xca, yca)
    best_th, best_acc = 0.55, 0.0
    for th in np.arange(0.52, 0.80, 0.01):
        sel = mask_ca & (conf_ca >= th)
        if int(sel.sum()) < MIN_SELECTIVE_SAMPLES:
            break
        acc = float(hit_ca[sel].mean())
        if acc > best_acc:
            best_th, best_acc = round(float(th), 2), acc

    conf_te, hit_te, mask_te = evaluate(Xte, yte)
    sel_te = mask_te & (conf_te >= best_th)
    n_te = int(sel_te.sum())
    selective = float(hit_te[sel_te].mean()) if n_te >= MIN_TEST_SAMPLES else 0.0
    best = {
        "threshold": best_th,
        "selective_accuracy": selective,
        "coverage": n_te / len(Xte) if len(Xte) else 0.0,
        "selective_samples": n_te,
    }
    accuracy = float(hit_te.mean())

    # retreina com todos os dados (mais recentes) mantendo o limite calibrado
    final = _build_ensemble()
    final.fit(X.values, y.values)
    bundle = {"model": final, "version": MODEL_VERSION, "horizon": horizon, **best}
    MODELS_DIR.mkdir(exist_ok=True)
    joblib.dump(bundle, MODELS_DIR / f"{pair}_{timeframe}_v{MODEL_VERSION}.joblib")
    return {"accuracy": accuracy, **best}


async def train_pair(pair: str, timeframe: str, df=None, horizon: int = 1) -> dict:
    if df is None:
        interval, period = market.TIMEFRAMES.get(timeframe, market.TIMEFRAMES["5m"])
        df = await asyncio.to_thread(market._download, pair, interval, period)
    X, y = build_dataset(df, horizon)
    if len(X) < 300:
        raise RuntimeError(f"dados insuficientes para treinar {pair} ({len(X)} amostras)")
    res = await asyncio.to_thread(_train_sync, pair, timeframe, X, y, horizon)
    _pipeline_cache.pop(f"{pair}_{timeframe}", None)
    return {**res, "samples": int(len(X))}


def _load(pair: str, timeframe: str):
    key = f"{pair}_{timeframe}"
    if key not in _pipeline_cache:
        path = MODELS_DIR / f"{key}_v{MODEL_VERSION}.joblib"
        if not path.exists():
            return None
        _pipeline_cache[key] = joblib.load(path)
    return _pipeline_cache[key]


def _confluence(direction: str, feats: dict) -> tuple[int, bool]:
    """Confluência técnica: quantos dos 3 filtros (EMA, MACD, RSI) concordam
    com a direção prevista; bloqueia sobrecompra/sobrevenda e mercado sem tendência (ADX)."""
    if direction == "CALL":
        votes = int(feats["ema9_diff"] > 0) + int(feats["macd_hist"] > 0) + int(feats["rsi"] > 50)
        blocked = feats["rsi"] >= 75 or feats["stoch_k"] >= 85
    else:
        votes = int(feats["ema9_diff"] < 0) + int(feats["macd_hist"] < 0) + int(feats["rsi"] < 50)
        blocked = feats["rsi"] <= 25 or feats["stoch_k"] <= 15
    blocked = blocked or feats["adx"] < MIN_ADX
    return votes, blocked


def _higher_tf_trend(df):
    """Tendência no tempo gráfico maior (15m), reamostrando as velas de 5m."""
    try:
        htf = (
            df.resample("15min")
            .agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"})
            .dropna()
        )
        if len(htf) < 30:
            return None
        close = htf["Close"]
        ema21 = close.ewm(span=21, adjust=False).mean()
        ema9 = close.ewm(span=9, adjust=False).mean()
        if close.iloc[-1] > ema21.iloc[-1] and ema9.iloc[-1] > ema21.iloc[-1]:
            return "CALL"
        if close.iloc[-1] < ema21.iloc[-1] and ema9.iloc[-1] < ema21.iloc[-1]:
            return "PUT"
        return "NEUTRO"
    except Exception:
        return None


async def predict(pair: str, timeframe: str, df=None, min_conf: float = 0.6):
    bundle = _load(pair, timeframe)
    if bundle is None:
        return None
    # modo assertivo: par sem acerto comprovado fora da amostra não opera
    if bundle["selective_accuracy"] < ASSERTIVE_FLOOR:
        return None
    if df is None:
        df = await market.get_candles(pair, timeframe)
    snap = market.latest_snapshot(df, timeframe)
    if not snap or not snap["fresh"]:
        return None
    row = np.array([[snap["features"][f] for f in market.FEATURES]])
    p_up = float(bundle["model"].predict_proba(row)[0][1])
    direction = "CALL" if p_up >= 0.5 else "PUT"
    confidence = max(p_up, 1 - p_up)
    if confidence < max(min_conf, bundle["threshold"]):
        return None
    votes, blocked = _confluence(direction, snap["features"])
    if blocked or votes < 2:
        return None  # modelos e indicadores não concordam — sinal de baixa qualidade
    if timeframe == "5m":
        htf = _higher_tf_trend(df)
        if htf is not None and htf != direction:
            return None  # contra a tendência de 15m
        snap["indicators"]["tendencia_15m"] = "confirma" if htf else "n/d"
    snap["indicators"]["confluencia"] = f"{votes}/3"
    snap["indicators"]["acerto_hist"] = round(bundle["selective_accuracy"] * 100, 1)
    return {
        "direction": direction,
        "confidence": confidence,
        "price": snap["price"],
        "indicators": snap["indicators"],
    }
