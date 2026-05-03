"""
sen_indicators.py — Technical indicators (pure pandas/numpy)
Tách khỏi main script để dễ test và backtest.
"""

from typing import Dict, Optional, Tuple
import numpy as np
import pandas as pd


# ──────────────────────────────────────────────────────────────────────
# BASIC INDICATORS
# ──────────────────────────────────────────────────────────────────────

def calc_rsi(series: pd.Series, period: int = 14) -> float:
    """RSI(period) — returns last value, 50 nếu không đủ data."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
    avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1]) if not rsi.empty and not pd.isna(rsi.iloc[-1]) else 50.0


def calc_ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def calc_macd(series: pd.Series) -> Dict:
    """MACD(12,26,9)."""
    ema12 = calc_ema(series, 12)
    ema26 = calc_ema(series, 26)
    macd_line = ema12 - ema26
    signal_line = calc_ema(macd_line, 9)
    hist = macd_line - signal_line
    return {
        'macd': round(float(macd_line.iloc[-1]), 4),
        'signal': round(float(signal_line.iloc[-1]), 4),
        'histogram': round(float(hist.iloc[-1]), 4),
        'crossover': 'bullish' if hist.iloc[-1] > 0 else 'bearish',
    }


def calc_ma(series: pd.Series, period: int) -> Optional[float]:
    if len(series) < period:
        return None
    return float(series.rolling(period).mean().iloc[-1])


def calc_atr(df: pd.DataFrame, period: int = 14) -> Optional[float]:
    """Average True Range — dùng cho stop loss."""
    if len(df) < period + 1:
        return None
    high = df['high']
    low = df['low']
    close = df['close']
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    atr = tr.rolling(period).mean().iloc[-1]
    return float(atr) if not pd.isna(atr) else None


def calc_atr_pct(df: pd.DataFrame, period: int = 14) -> Optional[float]:
    """ATR as % of current price — chuẩn hóa volatility cross-stocks."""
    atr = calc_atr(df, period)
    if atr is None:
        return None
    cur = float(df['close'].iloc[-1])
    return (atr / cur * 100) if cur > 0 else None


# ──────────────────────────────────────────────────────────────────────
# RELATIVE STRENGTH (CANSLIM L)
# ──────────────────────────────────────────────────────────────────────

def calc_rs_rating(stock_returns: pd.Series, index_returns: pd.Series) -> float:
    """
    RS Rating 0-100, 50 = neutral.
    Weighted: 60% full 63D + 40% recent 20D.
    """
    n = min(63, len(stock_returns), len(index_returns))
    if n < 5:
        return 50.0

    sr = stock_returns.iloc[-n:].reset_index(drop=True)
    ir = index_returns.iloc[-n:].reset_index(drop=True)

    cum_stock = (1 + sr).cumprod().iloc[-1] - 1
    cum_idx = (1 + ir).cumprod().iloc[-1] - 1

    n20 = min(20, n)
    cum_stock_20 = (1 + sr.iloc[-n20:]).cumprod().iloc[-1] - 1
    cum_idx_20 = (1 + ir.iloc[-n20:]).cumprod().iloc[-1] - 1

    rel_full = cum_stock - cum_idx
    rel_recent = cum_stock_20 - cum_idx_20
    rel = 0.6 * rel_full + 0.4 * rel_recent

    score = 50 + 50 * float(np.tanh(rel / 0.15))
    return float(max(0, min(100, score)))


# ──────────────────────────────────────────────────────────────────────
# VOLUME (CANSLIM I + S)
# ──────────────────────────────────────────────────────────────────────

def calc_volume_surge(vol_series: pd.Series, lookback: int = 50) -> float:
    """Volume surge = recent 5D avg / 50D base avg."""
    if len(vol_series) < lookback + 5:
        return 1.0
    avg_recent = vol_series.iloc[-5:].mean()
    avg_base = vol_series.iloc[-lookback:-5].mean()
    if avg_base <= 0:
        return 1.0
    return float(avg_recent / avg_base)


def calc_smart_volume_surge(df: pd.DataFrame, lookback: int = 50) -> Tuple[float, str]:
    """
    Improved volume surge: phân biệt accumulation vs distribution.
    Trả (surge_ratio, classification):
      - 'accumulation': vol surge + giá tăng → tích lũy (bullish)
      - 'distribution': vol surge + giá giảm → phân phối (bearish)
      - 'neutral': vol bình thường
      - 'price_only': giá tăng nhưng vol yếu → kém tin cậy
    """
    if len(df) < lookback + 5:
        return 1.0, 'neutral'

    vol = df['volume']
    close = df['close']
    open_ = df.get('open', close.shift(1))

    avg_recent = vol.iloc[-5:].mean()
    avg_base = vol.iloc[-lookback:-5].mean()
    if avg_base <= 0:
        return 1.0, 'neutral'

    surge = float(avg_recent / avg_base)

    # Đếm phiên up/down trong 5D recent
    recent_close = close.iloc[-5:].values
    recent_open = open_.iloc[-5:].values
    up_days = sum(1 for c, o in zip(recent_close, recent_open) if c > o)
    down_days = 5 - up_days

    # 5D return
    ret_5d = float(close.iloc[-1] / close.iloc[-6] - 1) if len(close) >= 6 else 0

    if surge >= 1.3:
        if up_days >= 3 and ret_5d > 0:
            return surge, 'accumulation'
        elif down_days >= 3 and ret_5d < 0:
            return surge, 'distribution'
        else:
            return surge, 'mixed'
    elif ret_5d > 0.03 and surge < 0.9:
        return surge, 'price_only'  # red flag: giá tăng mà vol thấp
    else:
        return surge, 'neutral'


# ──────────────────────────────────────────────────────────────────────
# 52-WEEK HIGH (CANSLIM N)
# ──────────────────────────────────────────────────────────────────────

def calc_distance_from_high(series: pd.Series, weeks: int = 52) -> float:
    """% below 52-week high."""
    n = min(weeks * 5, len(series))
    high_52w = series.iloc[-n:].max()
    current = series.iloc[-1]
    if high_52w <= 0:
        return 100.0
    return float((high_52w - current) / high_52w * 100)


def is_breakout(df: pd.DataFrame, lookback_weeks: int = 52,
                proximity_pct: float = 3.0) -> bool:
    """
    Breakout = giá hôm nay >= 97% đỉnh 52w VÀ volume surge.
    """
    if len(df) < 50:
        return False
    n = min(lookback_weeks * 5, len(df))
    high_52w = df['close'].iloc[-n:].max()
    cur = df['close'].iloc[-1]
    if high_52w <= 0:
        return False
    near_high = (high_52w - cur) / high_52w * 100 <= proximity_pct
    surge, classification = calc_smart_volume_surge(df)
    return near_high and surge >= 1.3 and classification == 'accumulation'


# ──────────────────────────────────────────────────────────────────────
# MARKET SCORING (no AI, pure rules)
# ──────────────────────────────────────────────────────────────────────

def calc_market_score(rsi: float, macd: Dict, price: float,
                      ma20: Optional[float], ma50: Optional[float],
                      ma200: Optional[float],
                      breadth_pct: Optional[float]) -> Tuple[int, str]:
    """
    Market score 0-100.
    Returns (score, signal).

    Signals:
      BULLISH (≥70): full risk-on, có thể mua mới
      LEANING_BULL (55-69): mua chọn lọc, prefer leaders
      NEUTRAL (46-54): chờ xác nhận, hold positions
      LEANING_BEAR (31-45): chỉ giữ winners, cắt losers, không mua mới
      BEARISH (≤30): cash-heavy, defensive only
    """
    score = 50

    # Trend (MA alignment) — max ±20
    if ma20 and ma50 and ma200:
        if price > ma20 > ma50 > ma200:
            score += 20
        elif price > ma20 > ma50:
            score += 12
        elif price > ma20:
            score += 6
        elif price < ma20 < ma50 < ma200:
            score -= 20
        elif price < ma20 < ma50:
            score -= 12
        elif price < ma20:
            score -= 6

    # RSI — max ±15
    if 50 <= rsi <= 70:
        score += 15
    elif rsi > 70:
        score += 5
    elif 40 <= rsi < 50:
        score -= 5
    elif rsi < 30:
        score -= 15
    elif rsi < 40:
        score -= 10

    # MACD — max ±10
    if macd.get('crossover') == 'bullish':
        score += 10 if macd.get('histogram', 0) > 0.5 else 5
    else:
        score -= 10 if macd.get('histogram', 0) < -0.5 else 5

    # Breadth — max ±5
    if breadth_pct is not None:
        if breadth_pct >= 60:
            score += 5
        elif breadth_pct >= 50:
            score += 2
        elif breadth_pct < 35:
            score -= 5
        elif breadth_pct < 45:
            score -= 2

    score = max(0, min(100, score))

    if score >= 70:
        signal = 'BULLISH'
    elif score >= 55:
        signal = 'LEANING_BULL'
    elif score <= 30:
        signal = 'BEARISH'
    elif score <= 45:
        signal = 'LEANING_BEAR'
    else:
        signal = 'NEUTRAL'

    return score, signal


# Mode tương ứng với market signal — dùng để gate buying
MARKET_BUY_MODE = {
    'BULLISH': 'FULL',          # mua bình thường
    'LEANING_BULL': 'SELECTIVE', # chỉ mua RS ≥ 75 + breakout
    'NEUTRAL': 'HOLD',           # không mua mới, giữ positions
    'LEANING_BEAR': 'TRIM',      # cắt losers, không mua mới
    'BEARISH': 'CASH',           # cash-heavy, exit signals
}
