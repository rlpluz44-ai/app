import asyncio
from pathlib import Path

import joblib
import numpy as np

import market

MODELS_DIR = Path(__file__).parent / "models"
MODEL_VERSION = 5
MIN_ADX = 18.0  # só opera com tendência minimamente definida
MIN_TEST_SAMPLES = 30
MIN_SELECTIVE_SAMPLES = 50
# ponto de equilíbrio com payout de 85% é ~54%; exigimos margem acima disso
_pipeline_cache: dict[str, dict] = {}
_prediction_cache: dict[tuple[str, str, float, bool], tuple[object, dict | None]] = {}


def build_dataset(df, horizon: int = 1):
    ind = market.add_indicators(df)
    X = ind[market.FEATURES].replace([np.inf, -np.inf], np.nan)
    future = df["Close"].shift(-horizon)
    y = (future > df["Close"]).astype(int)
    valid = (
        future.notna()
        & X.notna().all(axis=1)
        & np.isfinite(X.to_numpy()).all(axis=1)
        & (future != df["Close"])
    )
    return X[valid], y[valid]


def _filter_mask(X, p_up):
    """Mesmo filtro técnico usado ao vivo, vetorizado (para medir o acerto real)."""
    call = p_up >= 0.5
    votes_call = (
        (X["ema9_diff"] > 0).astype(int)
        + (X["macd_hist"] > 0).astype(int)
        + (X["rsi"] > 50).astype(int)
        + (X["body_ratio"] > 0).astype(int)
    )
    votes_put = (
        (X["ema9_diff"] < 0).astype(int)
        + (X["macd_hist"] < 0).astype(int)
        + (X["rsi"] < 50).astype(int)
        + (X["body_ratio"] < 0).astype(int)
    )
    votes = np.where(call, votes_call, votes_put)
    macd_aligned = np.where(call, X["macd_hist"] > 0, X["macd_hist"] < 0)
    body_aligned = np.where(call, X["body_ratio"] > 0, X["body_ratio"] < 0)
    blocked_call = (X["rsi"] >= 75) | (X["stoch_k"] >= 85)
    blocked_put = (X["rsi"] <= 25) | (X["stoch_k"] <= 15)
    blocked = np.where(call, blocked_call, blocked_put)
    return (votes >= 3) & macd_aligned & body_aligned & (~blocked) & (X["adx"].values >= MIN_ADX)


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
    key = f"{pair}_{timeframe}"
    _pipeline_cache.pop(key, None)
    stale_keys = [
        cache_key
        for cache_key in _prediction_cache
        if cache_key[0] == pair and cache_key[1] == timeframe
    ]
    for cache_key in stale_keys:
        _prediction_cache.pop(cache_key, None)
    return {**res, "samples": int(len(X))}


def _load(pair: str, timeframe: str):
    key = f"{pair}_{timeframe}"
    if key not in _pipeline_cache:
        path = MODELS_DIR / f"{key}_v{MODEL_VERSION}.joblib"
        if not path.exists():
            return None
        try:
            bundle = joblib.load(path)
            if (
                not isinstance(bundle, dict)
                or bundle.get("version") != MODEL_VERSION
                or bundle.get("model") is None
                or "threshold" not in bundle
                or "selective_accuracy" not in bundle
            ):
                return None
            _pipeline_cache[key] = bundle
        except Exception:
            _pipeline_cache.pop(key, None)
            return None
    return _pipeline_cache[key]


def _confluence(direction: str, feats: dict) -> tuple[int, bool]:
    """Confluência de EMA, MACD, RSI e corpo da vela, com bloqueio por extremos e ADX."""
    if direction == "CALL":
        votes = (
            int(feats["ema9_diff"] > 0)
            + int(feats["macd_hist"] > 0)
            + int(feats["rsi"] > 50)
            + int(feats["body_ratio"] > 0)
        )
        blocked = feats["rsi"] >= 75 or feats["stoch_k"] >= 85
        macd_aligned = feats["macd_hist"] > 0
        body_aligned = feats["body_ratio"] > 0
    else:
        votes = (
            int(feats["ema9_diff"] < 0)
            + int(feats["macd_hist"] < 0)
            + int(feats["rsi"] < 50)
            + int(feats["body_ratio"] < 0)
        )
        blocked = feats["rsi"] <= 25 or feats["stoch_k"] <= 15
        macd_aligned = feats["macd_hist"] < 0
        body_aligned = feats["body_ratio"] < 0
    blocked = blocked or feats["adx"] < MIN_ADX
    return votes, blocked or not macd_aligned or not body_aligned


def required_confluence_votes(aggressive: bool = False) -> int:
    return 2 if aggressive else 3


def ensemble_agreement(model, row: np.ndarray) -> tuple[float, float]:
    """Retorna acordo direcional e desvio das probabilidades dos modelos internos."""
    estimators = getattr(model, "estimators_", None)
    if estimators is None:
        estimators = getattr(model, "estimators", None)
    if not estimators:
        return 1.0, 0.0
    try:
        probabilities = []
        directions = []
        for estimator in estimators:
            probability = float(estimator.predict_proba(row)[0][1])
            probabilities.append(probability)
            directions.append(probability >= 0.5)
        agreement = float(sum(directions) / len(directions))
        directional_agreement = max(agreement, 1.0 - agreement)
        dispersion = float(np.std(probabilities))
        return directional_agreement, dispersion
    except (AttributeError, IndexError, TypeError, ValueError):
        return 0.0, 1.0


def market_regime(feats: dict) -> str:
    """Classifica o contexto atual sem depender de um único indicador."""
    adx = float(feats.get("adx", 0.0))
    bb_pos = float(feats.get("bb_pos", 0.5))
    atr_norm = float(feats.get("atr_norm", 0.0))
    rsi_slope = float(feats.get("rsi_slope", 0.0))

    if atr_norm >= 0.004 or (bb_pos < 0.05 or bb_pos > 0.95 and abs(rsi_slope) > 8):
        return "VOLATIL"
    if adx >= 25 and abs(float(feats.get("ema50_diff", 0.0))) >= 0.0008:
        return "TENDENCIA"
    if adx < 18 or (bb_pos >= 0.35 and bb_pos <= 0.65):
        return "FAIXA"
    return "TRANSICAO"


def regime_min_confidence(feats: dict, base: float, aggressive: bool = False) -> tuple[str, float]:
    regime = market_regime(feats)
    adjustment = {
        "TENDENCIA": 0.01,
        "TRANSICAO": 0.04,
        "FAIXA": 0.07,
        "VOLATIL": 0.10,
    }[regime]
    if aggressive:
        adjustment *= 0.50
    return regime, float(min(0.92, base + adjustment))


def neural_quality_score(direction: str, feats: dict, confidence: float, votes: int) -> float:
    """Pontuação sintética do sinal: combina confiança da rede, confluência e força da tendência.
    Sinais fracos, mesmo com probabilidade marginal, são rejeitados antes da execução real.
    """
    vote_ratio = votes / 4.0
    adj_conf = confidence if direction == "CALL" else 1.0 - confidence
    adx_score = min(max(feats.get("adx", 0.0) / 35.0, 0.0), 1.0)
    body_score = min(abs(feats.get("body_ratio", 0.0)) * 2.5, 1.0)
    volatility_score = min(max(feats.get("atr_norm", 0.0) * 150.0, 0.0), 1.0)
    quality = (0.55 * adj_conf) + (0.25 * vote_ratio) + (0.10 * adx_score) + (0.05 * body_score) + (0.05 * volatility_score)
    return float(np.clip(quality, 0.0, 1.0))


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


async def predict(pair: str, timeframe: str, df=None, min_conf: float = 0.6, aggressive: bool = False):
    bundle = _load(pair, timeframe)
    if bundle is None:
        return None
    # modo assertivo: par sem acerto comprovado fora da amostra não opera
    if bundle["selective_accuracy"] < (0.56):
        return None
    if df is None:
        df = await market.get_candles(pair, timeframe)
    snap = market.latest_snapshot(df, timeframe)
    if not snap or not snap["fresh"]:
        return None
    candle_at = snap["candle_at"]
    cache_stamp = (
        candle_at,
        tuple(round(snap["features"][feature], 10) for feature in market.FEATURES),
    )
    cache_key = (pair, timeframe, min_conf, aggressive)
    cached = _prediction_cache.get(cache_key)
    if cached is not None and cached[0] == cache_stamp:
        return cached[1]

    def cache_result(result):
        _prediction_cache[cache_key] = (cache_stamp, result)
        return result

    try:
        row = np.array([[snap["features"][f] for f in market.FEATURES]])
        if not np.isfinite(row).all():
            return cache_result(None)
        p_up = float(bundle["model"].predict_proba(row)[0][1])
    except (AttributeError, KeyError, TypeError, ValueError):
        _pipeline_cache.pop(f"{pair}_{timeframe}", None)
        return cache_result(None)
    direction = "CALL" if p_up >= 0.5 else "PUT"
    confidence = max(p_up, 1 - p_up)
    agreement, dispersion = ensemble_agreement(bundle["model"], row)
    minimum_agreement = 2 / 3 if aggressive else 1.0
    maximum_dispersion = 0.22 if aggressive else 0.14
    if agreement < minimum_agreement or dispersion > maximum_dispersion:
        return cache_result(None)
    if confidence < max(min_conf, bundle["threshold"]):
        return cache_result(None)
    votes, blocked = _confluence(direction, snap["features"])
    if blocked or votes < required_confluence_votes(aggressive):
        return cache_result(None)  # modelos e indicadores não concordam — sinal de baixa qualidade
    signal_quality = neural_quality_score(direction, snap["features"], confidence, votes)
    regime, regime_threshold = regime_min_confidence(
        snap["features"], max(min_conf, bundle["threshold"]), aggressive
    )
    if confidence < regime_threshold or signal_quality < regime_threshold:
        return cache_result(None)  # score sintético muito fraco para entrar ao vivo
    if timeframe in {"1m", "5m"}:
        htf = _higher_tf_trend(df)
        if htf is not None and htf != direction:
            return cache_result(None)  # contra a tendência de 15m
        snap["indicators"]["tendencia_15m"] = "confirma" if htf else "n/d"
    snap["indicators"]["confluencia"] = f"{votes}/4"
    snap["indicators"]["acerto_hist"] = round(bundle["selective_accuracy"] * 100, 1)
    snap["indicators"]["score_neural"] = round(signal_quality, 3)
    snap["indicators"]["regime"] = regime
    snap["indicators"]["limiar_regime"] = round(regime_threshold, 3)
    return cache_result({
        "direction": direction,
        "confidence": confidence,
        "price": snap["price"],
        "indicators": snap["indicators"],
        "candle_at": candle_at,
    })
