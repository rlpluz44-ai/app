import asyncio
from pathlib import Path

import joblib
import numpy as np

import market

MODELS_DIR = Path(__file__).parent / "models"
HORIZON = 3  # candles ahead used as the prediction target
_pipeline_cache: dict[str, object] = {}


def build_dataset(df):
    ind = market.add_indicators(df)
    X = ind[market.FEATURES]
    future = df["Close"].shift(-HORIZON)
    y = (future > df["Close"]).astype(int)
    valid = future.notna() & X.notna().all(axis=1)
    return X[valid], y[valid]


def _train_sync(pair: str, timeframe: str, X, y) -> float:
    from sklearn.model_selection import train_test_split
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, shuffle=False)
    pipe = Pipeline(
        [
            ("scaler", StandardScaler()),
            (
                "mlp",
                MLPClassifier(
                    hidden_layer_sizes=(48, 24),
                    activation="relu",
                    max_iter=300,
                    early_stopping=True,
                    validation_fraction=0.1,
                    random_state=42,
                ),
            ),
        ]
    )
    pipe.fit(Xtr, ytr)
    accuracy = float(pipe.score(Xte, yte))
    MODELS_DIR.mkdir(exist_ok=True)
    joblib.dump(pipe, MODELS_DIR / f"{pair}_{timeframe}.joblib")
    return accuracy


async def train_pair(pair: str, timeframe: str) -> dict:
    interval, period = market.TIMEFRAMES.get(timeframe, market.TIMEFRAMES["5m"])
    df = await asyncio.to_thread(market._download, pair, interval, period)
    X, y = build_dataset(df)
    if len(X) < 300:
        raise RuntimeError(f"dados insuficientes para treinar {pair} ({len(X)} amostras)")
    accuracy = await asyncio.to_thread(_train_sync, pair, timeframe, X, y)
    _pipeline_cache.pop(f"{pair}_{timeframe}", None)
    return {"accuracy": accuracy, "samples": int(len(X))}


def _load(pair: str, timeframe: str):
    key = f"{pair}_{timeframe}"
    if key not in _pipeline_cache:
        path = MODELS_DIR / f"{key}.joblib"
        if not path.exists():
            return None
        _pipeline_cache[key] = joblib.load(path)
    return _pipeline_cache[key]


async def predict(pair: str, timeframe: str):
    pipe = _load(pair, timeframe)
    if pipe is None:
        return None
    df = await market.get_candles(pair, timeframe)
    snap = market.latest_snapshot(df, timeframe)
    if not snap or not snap["fresh"]:
        return None
    row = np.array([[snap["features"][f] for f in market.FEATURES]])
    proba = pipe.predict_proba(row)[0]
    p_up = float(proba[1])
    direction = "CALL" if p_up >= 0.5 else "PUT"
    return {
        "direction": direction,
        "confidence": max(p_up, 1 - p_up),
        "price": snap["price"],
        "indicators": snap["indicators"],
    }
