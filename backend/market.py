import asyncio
import re
import time

import numpy as np
import pandas as pd
import yfinance as yf

PAIRS = {
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X",
    "USDCAD": "USDCAD=X",
    "USDCHF": "USDCHF=X",
    "EURJPY": "EURJPY=X",
    "EURGBP": "EURGBP=X",
}

# pares OTC da IQ Option (feed sintético da corretora, disponível fora do horário
# do mercado comum) — só os suportados pela biblioteca; requerem corretora conectada
OTC_PAIRS = {
    f"{p}-OTC": f"{p}-OTC"
    for p in ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "EURJPY", "EURGBP"]
}
CRYPTO_PAIRS = frozenset({"BTCUSD", "ETHUSD", "LTCUSD", "BCHUSD", "XRPUSD"})
# Symbols supported by the broker binary options feed; live availability is
# checked by the broker and varies by account/region.
BROKER_PAIRS = dict(OTC_PAIRS)
VALID_PAIRS = {**PAIRS, **BROKER_PAIRS}
_STATIC_BROKER_PAIRS = set(BROKER_PAIRS)
_dynamic_binary_pairs: set[str] = set()
_BINARY_FX_PAIR = re.compile(r"^[A-Z]{6}(?:-OTC)?$")

TIMEFRAMES = {"1m": ("1m", "7d"), "5m": ("5m", "30d"), "15m": ("15m", "60d")}
TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15}
# how old the newest candle may be (in minutes) before data counts as stale
FRESH_LIMIT_MIN = {"1m": 5, "5m": 15, "15m": 45}


def register_binary_currency_pairs(pairs: list[str]) -> list[str]:
    registered = []
    for pair in pairs:
        normalized = str(pair).replace(" ", "").upper()
        if not _BINARY_FX_PAIR.fullmatch(normalized) or normalized in CRYPTO_PAIRS:
            continue
        registered.append(normalized)
    discovered = set(registered)
    for pair in _dynamic_binary_pairs - discovered:
        if pair not in _STATIC_BROKER_PAIRS:
            BROKER_PAIRS.pop(pair, None)
            VALID_PAIRS.pop(pair, None)
            if pair in PAIRS:
                VALID_PAIRS[pair] = PAIRS[pair]
    for pair in discovered:
        BROKER_PAIRS[pair] = pair
        VALID_PAIRS[pair] = pair
    _dynamic_binary_pairs.clear()
    _dynamic_binary_pairs.update(discovered)
    return sorted(set(registered))


def clear_binary_currency_pairs() -> None:
    for pair in _dynamic_binary_pairs:
        if pair not in _STATIC_BROKER_PAIRS:
            BROKER_PAIRS.pop(pair, None)
            VALID_PAIRS.pop(pair, None)
            if pair in PAIRS:
                VALID_PAIRS[pair] = PAIRS[pair]
    _dynamic_binary_pairs.clear()

FEATURES = [
    "rsi",
    "macd",
    "macd_signal",
    "macd_hist",
    "ema9_diff",
    "ema21_diff",
    "bb_pos",
    "atr_norm",
    "stoch_k",
    "stoch_d",
    "ret1",
    "ret3",
    "ema50_diff",
    "adx",
    "rsi_slope",
    "body_ratio",
]

_cache: dict[str, tuple[float, pd.DataFrame]] = {}
CACHE_TTL = 45.0
_live_cache: dict[str, tuple[float, pd.DataFrame]] = {}
LIVE_CACHE_TTL = 5.0


def _download(pair: str, interval: str, period: str, include_forming: bool = False) -> pd.DataFrame:
    df = yf.download(
        PAIRS[pair], period=period, interval=interval,
        auto_adjust=False, progress=False, threads=False,
    )
    if df is None or df.empty:
        raise RuntimeError(f"sem dados de candles para {pair}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close"]].dropna()
    return df if include_forming else df.iloc[:-1]


async def get_candles(pair: str, timeframe: str) -> pd.DataFrame:
    key = f"{pair}:{timeframe}"
    cached = _cache.get(key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL:
        return cached[1]
    interval, period = TIMEFRAMES.get(timeframe, TIMEFRAMES["5m"])
    try:
        df = await asyncio.to_thread(_download, pair, interval, period)
    except Exception:
        # feed instável: usa o último dado válido (o filtro de frescor evita sinais com dado velho)
        if cached:
            return cached[1]
        raise
    _cache[key] = (time.monotonic(), df)
    return df


async def get_live_candles(pair: str, timeframe: str) -> pd.DataFrame:
    key = f"{pair}:{timeframe}"
    cached = _live_cache.get(key)
    if cached and time.monotonic() - cached[0] < LIVE_CACHE_TTL:
        return cached[1]
    interval, period = TIMEFRAMES.get(timeframe, TIMEFRAMES["5m"])
    try:
        df = await asyncio.to_thread(_download, pair, interval, period, True)
    except Exception:
        if cached:
            return cached[1]
        raise
    _live_cache[key] = (time.monotonic(), df)
    return df


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close, high, low = out["Close"], out["High"], out["Low"]

    # RSI (Wilder)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi"] = 100 - 100 / (1 + rs)

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    out["macd"] = macd
    out["macd_signal"] = macd.ewm(span=9, adjust=False).mean()
    out["macd_hist"] = macd - out["macd_signal"]

    out["ema9_diff"] = close / close.ewm(span=9, adjust=False).mean() - 1
    out["ema21_diff"] = close / close.ewm(span=21, adjust=False).mean() - 1

    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    upper, lower = sma20 + 2 * std20, sma20 - 2 * std20
    out["bb_pos"] = (close - lower) / (upper - lower).replace(0, np.nan)

    prev_close = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    out["atr_norm"] = tr.ewm(alpha=1 / 14, adjust=False).mean() / close

    ll = low.rolling(14).min()
    hh = high.rolling(14).max()
    out["stoch_k"] = 100 * (close - ll) / (hh - ll).replace(0, np.nan)
    out["stoch_d"] = out["stoch_k"].rolling(3).mean()

    out["ret1"] = close.pct_change(1)
    out["ret3"] = close.pct_change(3)

    out["ema50_diff"] = close / close.ewm(span=50, adjust=False).mean() - 1
    out["rsi_slope"] = out["rsi"].diff(3)
    out["body_ratio"] = (close - out["Open"]) / (high - low).replace(0, np.nan)

    # ADX (força da tendência)
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    atr14 = tr.ewm(alpha=1 / 14, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr14
    minus_di = 100 * minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    out["adx"] = dx.ewm(alpha=1 / 14, adjust=False).mean()
    return out


def candlestick_pattern_signal(df: pd.DataFrame) -> dict | None:
    """Detect common confirmed reversal/continuation patterns on closed OHLC candles."""
    if df is None or len(df) < 5:
        return None

    o, h, l, c = (df[name].astype(float).to_numpy() for name in ("Open", "High", "Low", "Close"))
    body_high = np.maximum(o, c)
    body_low = np.minimum(o, c)
    body = np.abs(c - o)
    span = h - l
    if np.any(span[-5:] <= 0):
        return None

    downtrend = c[-4] > c[-2]
    uptrend = c[-4] < c[-2]
    bullish: set[str] = set()
    bearish: set[str] = set()
    prev, cur = -2, -1

    if c[prev] < o[prev] and c[cur] > o[cur] and body_low[cur] <= body_low[prev] and body_high[cur] >= body_high[prev]:
        bullish.add("Bullish Engulfing")
    if c[prev] > o[prev] and c[cur] < o[cur] and body_low[cur] <= body_low[prev] and body_high[cur] >= body_high[prev]:
        bearish.add("Bearish Engulfing")

    lower_wick = body_low[cur] - l[cur]
    upper_wick = h[cur] - body_high[cur]
    hammer_shape = body[cur] <= span[cur] * 0.35 and lower_wick >= max(body[cur] * 2, span[cur] * 0.45) and upper_wick <= span[cur] * 0.25
    inverted_shape = body[cur] <= span[cur] * 0.35 and upper_wick >= max(body[cur] * 2, span[cur] * 0.45) and lower_wick <= span[cur] * 0.25
    if downtrend and hammer_shape:
        bullish.add("Hammer")
    if uptrend and hammer_shape:
        bearish.add("Hanging Man")
    if downtrend and inverted_shape:
        bullish.add("Inverted Hammer")
    if uptrend and inverted_shape:
        bearish.add("Shooting Star")

    midpoint_prev = (o[prev] + c[prev]) / 2
    if c[prev] < o[prev] and c[cur] > o[cur] and o[cur] <= c[prev] + span[prev] * 0.15 and midpoint_prev <= c[cur] < o[prev]:
        bullish.add("Piercing Line")
    if c[prev] > o[prev] and c[cur] < o[cur] and o[cur] >= c[prev] - span[prev] * 0.15 and o[prev] < c[cur] <= midpoint_prev:
        bearish.add("Dark Cloud Cover")

    inside_body = body_high[cur] <= body_high[prev] and body_low[cur] >= body_low[prev]
    if body[prev] >= span[prev] * 0.45 and inside_body:
        if body[cur] <= span[cur] * 0.1:
            if c[prev] < o[prev]:
                bullish.add("Bullish Harami Cross")
            elif c[prev] > o[prev]:
                bearish.add("Bearish Harami Cross")
        elif c[prev] < o[prev] and c[cur] > o[cur]:
            bullish.add("Bullish Harami")
        elif c[prev] > o[prev] and c[cur] < o[cur]:
            bearish.add("Bearish Harami")

    first, middle = -3, -2
    first_mid = (o[first] + c[first]) / 2
    middle_small = body[middle] <= body[first] * 0.4
    if body[first] >= span[first] * 0.45 and middle_small:
        if c[first] < o[first] and c[cur] > o[cur] and c[cur] >= first_mid:
            bullish.add("Morning Star")
        if c[first] > o[first] and c[cur] < o[cur] and c[cur] <= first_mid:
            bearish.add("Evening Star")
        if body[middle] <= span[middle] * 0.1:
            if c[first] < o[first] and c[cur] > o[cur] and c[cur] >= first_mid:
                bullish.add("Morning Doji Star")
            if c[first] > o[first] and c[cur] < o[cur] and c[cur] <= first_mid:
                bearish.add("Evening Doji Star")

    three = (-3, -2, -1)
    if all(c[i] > o[i] and body[i] >= span[i] * 0.4 for i in three) and c[-3] < c[-2] < c[-1] and o[-2] <= c[-3] and o[-1] <= c[-2]:
        bullish.add("Three White Soldiers")
    if all(c[i] < o[i] and body[i] >= span[i] * 0.4 for i in three) and c[-3] > c[-2] > c[-1] and o[-2] >= c[-3] and o[-1] >= c[-2]:
        bearish.add("Three Black Crows")

    avg_span = float(np.median(span[-5:-1]))
    tolerance = max(avg_span * 0.12, abs(c[cur]) * 1e-6)
    if c[-3] < o[-3] and c[-2] > o[-2] and c[-1] < o[-1] and abs(c[-3] - c[-1]) <= tolerance:
        bullish.add("Stick Sandwich")
    if c[-3] > o[-3] and c[-2] < o[-2] and c[-1] > o[-1] and abs(c[-3] - c[-1]) <= tolerance:
        bearish.add("Bearish Stick Sandwich")
    if c[prev] < o[prev] and c[cur] > o[cur] and abs(l[cur] - l[prev]) <= tolerance:
        bullish.add("Tweezer Bottom")
    if c[prev] < o[prev] and c[cur] < o[cur] and abs(c[cur] - c[prev]) <= tolerance and downtrend:
        bullish.add("Matching Low")
    if c[prev] > o[prev] and c[cur] < o[cur] and abs(h[cur] - h[prev]) <= tolerance:
        bearish.add("Tweezer Top")
    if c[prev] > o[prev] and c[cur] > o[cur] and abs(c[cur] - c[prev]) <= tolerance and uptrend:
        bearish.add("Matching High")

    if c[prev] < o[prev] and c[cur] > o[cur] and abs(c[cur] - c[prev]) <= tolerance:
        bullish.add("Meeting Lines")
    if c[prev] > o[prev] and c[cur] < o[cur] and abs(c[cur] - c[prev]) <= tolerance:
        bearish.add("Meeting Lines")
    if c[prev] < o[prev] and c[cur] > o[cur] and abs(o[cur] - o[prev]) <= tolerance:
        bullish.add("Separating Lines")
    if c[prev] > o[prev] and c[cur] < o[cur] and abs(o[cur] - o[prev]) <= tolerance:
        bearish.add("Separating Lines")

    mother = -3
    is_inside = h[-2] < h[mother] and l[-2] > l[mother]
    if is_inside and c[mother] < o[mother] and c[cur] > h[mother]:
        bullish.add("Inside Up")
    if is_inside and c[mother] > o[mother] and c[cur] < l[mother]:
        bearish.add("Inside Down")
    if h[cur] > h[prev] and l[cur] < l[prev]:
        if c[cur] > o[cur]:
            bullish.add("Outside Up")
        elif c[cur] < o[cur]:
            bearish.add("Outside Down")

    if len(c) >= 4:
        prior_three = (-4, -3, -2)
        if all(c[i] < o[i] for i in prior_three) and c[cur] > o[cur] and body[cur] >= sum(body[i] for i in prior_three):
            bullish.add("Bullish Three Line Strike")
        if all(c[i] > o[i] for i in prior_three) and c[cur] < o[cur] and body[cur] >= sum(body[i] for i in prior_three):
            bearish.add("Bearish Three Line Strike")

    if len(c) >= 5:
        a, b, d, e, f = range(-5, 0)
        if c[a] > o[a] and all(c[i] < o[i] and h[i] <= h[a] and l[i] >= l[a] for i in (b, d, e)) and c[f] > h[a]:
            bullish.add("Rising Three Methods")
        if c[a] < o[a] and all(c[i] > o[i] and h[i] <= h[a] and l[i] >= l[a] for i in (b, d, e)) and c[f] < l[a]:
            bearish.add("Falling Three Methods")

    if bullish and bearish:
        return None
    if bullish:
        return {"direction": "CALL", "patterns": sorted(bullish)}
    if bearish:
        return {"direction": "PUT", "patterns": sorted(bearish)}
    return None


def star_million_signal(df: pd.DataFrame) -> dict | None:
    """Replica as condições de entrada do indicador STAR MILLION 1.0."""
    if df is None or len(df) < 101:
        return None

    close = df["Close"]
    high = df["High"]
    low = df["Low"]
    open_price = df["Open"]
    hlc3 = (high + low + close) / 3

    base = hlc3.rolling(10).mean()
    hlc3_std = hlc3.rolling(10).std()
    high_band = base + hlc3_std * 2
    low_band = base - hlc3_std * 2

    base_2 = close.rolling(20).mean()
    close_std_20 = close.rolling(20).std()
    high_band_2 = base + close_std_20 * 2
    low_band_2 = base_2 - close_std_20 * 2

    media = close.rolling(20).mean()
    up_band = media + close_std_20 * 2.5
    down_band = media - close_std_20 * 2.5
    expo = close.ewm(span=100, adjust=False).mean()

    last = -1
    previous_close = close.shift(1)

    c1 = previous_close.iloc[last] < low_band.iloc[last] and open_price.iloc[last] < low_band.iloc[last] and close.iloc[last] >= low_band.iloc[last]
    v1 = previous_close.iloc[last] > high_band.iloc[last] and open_price.iloc[last] > high_band.iloc[last] and close.iloc[last] <= high_band.iloc[last]
    c2 = previous_close.iloc[last] < down_band.iloc[last] and down_band.iloc[last] > open_price.iloc[last] and down_band.iloc[last] <= close.iloc[last]
    v2 = previous_close.iloc[last] > up_band.iloc[last] and up_band.iloc[last] < open_price.iloc[last] and up_band.iloc[last] <= close.iloc[last]
    c3 = previous_close.iloc[last] < low_band_2.iloc[last] and low_band_2.iloc[last] > open_price.iloc[last] and close.iloc[last] >= low_band_2.iloc[last]
    v3 = previous_close.iloc[last] > high_band_2.iloc[last] and high_band_2.iloc[last] < open_price.iloc[last] and close.iloc[last] < high_band_2.iloc[last]
    rt1 = high.iloc[last] > up_band.iloc[last] and close.iloc[last] <= up_band.iloc[last] and expo.iloc[last] >= up_band.iloc[last]
    rt2 = low.iloc[last] < down_band.iloc[last] and close.iloc[last] >= down_band.iloc[last] and expo.iloc[last] <= down_band.iloc[last]

    buy = bool(c1 or c2 or c3 or rt2)
    sell = bool(v1 or v2 or v3 or rt1)
    if buy == sell:
        return None

    return {
        "direction": "CALL" if buy else "PUT",
        "confidence": 1.0,
        "price": float(close.iloc[last]),
        "candle_at": df.index[last].to_pydatetime(),
        "indicators": {
            "origem": "STAR MILLION 1.0",
            "banda_inferior": round(float(low_band.iloc[last]), 8),
            "banda_superior": round(float(high_band.iloc[last]), 8),
            "ema_100": round(float(expo.iloc[last]), 8),
            "condicao": "COMPRAR" if buy else "VENDER",
        },
    }


def pano_seta_signal(df: pd.DataFrame) -> dict | None:
    """Reproduz as condições das setas roxas do SCRIPT PANO+SETA ROXA."""
    if df is None or len(df) < 201:
        return None

    close, high, low, open_price = df["Close"], df["High"], df["Low"], df["Open"]
    hlc3 = (high + low + close) / 3
    ema21 = close.ewm(span=21, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    ema7_hlc3 = hlc3.ewm(span=7, adjust=False).mean()
    ema17_hlc3 = hlc3.ewm(span=17, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    relative_strength = gain / loss.replace(0, np.nan)
    rsi = 100 - 100 / (1 + relative_strength)
    rsi = rsi.mask((loss == 0) & (gain > 0), 100)
    rsi = rsi.mask((gain == 0) & (loss > 0), 0)

    last = -1
    previous = -2
    candle_range = high.iloc[last] - low.iloc[last]
    body = close.iloc[last] - open_price.iloc[last]
    if not np.isfinite(candle_range) or candle_range <= 0:
        return None

    buy = (
        close.iloc[last] > ema200.iloc[last]
        and ema21.iloc[last] > ema200.iloc[last]
        and body > candle_range * 0.5
        and ema7_hlc3.iloc[last] > ema17_hlc3.iloc[last]
        and ema7_hlc3.iloc[previous] <= ema17_hlc3.iloc[previous]
        and rsi.iloc[last] > 55
        and close.iloc[last] > ema21.iloc[last]
        and close.iloc[last] > open_price.iloc[last]
    )
    sell = (
        close.iloc[last] < ema200.iloc[last]
        and ema21.iloc[last] < ema200.iloc[last]
        and -body > candle_range * 0.5
        and ema7_hlc3.iloc[last] < ema17_hlc3.iloc[last]
        and ema7_hlc3.iloc[previous] >= ema17_hlc3.iloc[previous]
        and rsi.iloc[last] < 45
        and close.iloc[last] < ema21.iloc[last]
        and close.iloc[last] < open_price.iloc[last]
    )

    if buy == sell:
        return None
    return {
        "direction": "CALL" if buy else "PUT",
        "confidence": 1.0,
        "price": float(close.iloc[last]),
        "candle_at": df.index[last].to_pydatetime(),
        "indicators": {
            "origem": "SCRIPT PANO+SETA ROXA",
            "rsi": round(float(rsi.iloc[last]), 1),
            "ema21": float(ema21.iloc[last]),
            "ema200": float(ema200.iloc[last]),
        },
    }


def latest_snapshot(df: pd.DataFrame, timeframe: str = "5m") -> dict:
    """Indicator snapshot of the newest completed candle."""
    ind = add_indicators(df)
    last = ind.iloc[-1]
    feats = {f: float(last[f]) for f in FEATURES}
    if any(np.isnan(v) for v in feats.values()):
        return {}

    now = pd.Timestamp.now(tz=df.index.tz)
    age_min = (now - df.index[-1]).total_seconds() / 60
    limit = FRESH_LIMIT_MIN.get(timeframe, 15)

    return {
        "price": float(last["Close"]),
        "candle_at": df.index[-1].to_pydatetime(),
        "features": feats,
        "fresh": age_min <= limit,
        "age_min": round(age_min, 1),
        "indicators": {
            "rsi": round(feats["rsi"], 1),
            "macd_hist": float(f"{feats['macd_hist']:.6f}"),
            "stoch_k": round(feats["stoch_k"], 1),
            "ema_trend": "alta" if feats["ema9_diff"] > 0 else "baixa",
            "corpo_vela": (
                f"{'alta' if feats['body_ratio'] > 0 else 'baixa' if feats['body_ratio'] < 0 else 'neutra'} "
                f"{abs(feats['body_ratio']) * 100:.0f}%"
            ),
            "adx": round(feats["adx"], 1),
            "atr_pct": round(feats["atr_norm"] * 100, 3),
        },
    }


async def quotes(pairs: list[str]) -> dict:
    out: dict[str, dict] = {}
    for pair in pairs:
        if pair in OTC_PAIRS:
            out[pair] = {"price": None, "change_pct": None, "fresh": False}
            continue
        try:
            df = await get_candles(pair, "5m")
            snap = latest_snapshot(df, "5m")
            chg = 0.0
            if snap and len(df) > 12:
                chg = (snap["price"] / float(df["Close"].iloc[-13]) - 1) * 100
            out[pair] = {"price": snap["price"], "change_pct": round(chg, 2), "fresh": bool(snap.get("fresh"))}
        except Exception:
            out[pair] = {"price": None, "change_pct": None}
    return out
