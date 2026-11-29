import asyncio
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
VALID_PAIRS = {**PAIRS, **OTC_PAIRS}

TIMEFRAMES = {"1m": ("1m", "7d"), "5m": ("5m", "30d"), "15m": ("15m", "60d")}
TF_MINUTES = {"1m": 1, "5m": 5, "15m": 15}
# how old the newest candle may be (in minutes) before data counts as stale
FRESH_LIMIT_MIN = {"1m": 5, "5m": 15, "15m": 45}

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
