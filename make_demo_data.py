#!/usr/bin/env python3
"""
make_demo_data.py — Tạo synthetic OHLCV data để test backtest pipeline
khi không có vnstock connection (offline test).

Sinh ra ~30 stocks với patterns đa dạng:
  - 8 trending stocks (uptrend)
  - 5 breakout stocks (sideway → breakout)
  - 5 declining stocks (downtrend)
  - 7 sideway stocks
  - 5 volatile stocks (high vol)
+ VNI synthetic với 2 phases (bull → correction → recovery)

Output: cache_backtest/{SYMBOL}_KBS.parquet + VNINDEX_VCI.parquet
Chạy: python make_demo_data.py
Sau đó: python sen_backtest_runner.py (tự động pick up cache)
"""

import os
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache_backtest')
os.makedirs(CACHE_DIR, exist_ok=True)

# Settings
N_DAYS = 600  # ~2.5 năm trading days
END_DATE = datetime.now().date()
START_DATE = END_DATE - timedelta(days=int(N_DAYS * 1.45))  # account for weekends


def gen_dates(n: int) -> list:
    """Sinh chuỗi business days kết thúc ở END_DATE."""
    # Lấy nhiều hơn để chắc chắn đủ
    dates = pd.bdate_range(end=END_DATE, periods=n + 50)
    # Take last n
    return [d.strftime('%Y-%m-%d') for d in dates[-n:]]


def gen_ohlcv(close: np.ndarray, base_vol: int = 500_000) -> pd.DataFrame:
    """Build OHLCV từ close array."""
    n = len(close)
    daily_range = np.abs(np.random.randn(n)) * 0.015 + 0.005  # 0.5%-2% daily range
    high = close * (1 + daily_range)
    low = close * (1 - daily_range)
    open_ = close + np.random.randn(n) * close * 0.005

    # Volume: trend + random spikes
    vol = np.random.randint(int(base_vol * 0.5), int(base_vol * 1.5), n).astype(float)
    # Add 5% spike days (3x volume)
    spike_days = np.random.choice(n, size=int(n * 0.05), replace=False)
    vol[spike_days] *= 3

    return pd.DataFrame({
        'time': gen_dates(n),
        'open': np.round(open_).astype(int),
        'high': np.round(high).astype(int),
        'low': np.round(low).astype(int),
        'close': np.round(close).astype(int),
        'volume': vol.astype(int),
    })


def trending_stock(start: float, end: float, n: int, noise: float = 0.012) -> np.ndarray:
    """Smooth uptrend với noise."""
    trend = np.linspace(np.log(start), np.log(end), n)
    log_returns = np.diff(trend, prepend=trend[0]) + np.random.randn(n) * noise
    return np.exp(np.cumsum(log_returns)) * start / np.exp(log_returns[0])


def breakout_stock(base: float, breakout_ratio: float, n: int) -> np.ndarray:
    """Sideway → breakout (consolidation 60% time, breakout 40%)."""
    n_side = int(n * 0.6)
    n_break = n - n_side
    side = base + np.cumsum(np.random.randn(n_side) * base * 0.005)
    side = np.clip(side, base * 0.92, base * 1.08)  # bound sideway
    target = base * breakout_ratio
    break_part = trending_stock(side[-1], target, n_break, noise=0.018)
    return np.concatenate([side, break_part])


def declining_stock(start: float, end: float, n: int) -> np.ndarray:
    return trending_stock(start, end, n, noise=0.018)


def volatile_stock(base: float, n: int, vol: float = 0.025) -> np.ndarray:
    log_returns = np.random.randn(n) * vol
    return base * np.exp(np.cumsum(log_returns))


def gen_vni(n: int) -> pd.DataFrame:
    """VNI: 3 phase (bull → correction → recovery)."""
    p1 = int(n * 0.4)  # bull
    p2 = int(n * 0.25)  # correction
    p3 = n - p1 - p2  # recovery

    bull = trending_stock(1100, 1330, p1, noise=0.008)
    correction = trending_stock(bull[-1], bull[-1] * 0.88, p2, noise=0.012)
    recovery = trending_stock(correction[-1], correction[-1] * 1.18, p3, noise=0.009)
    close = np.concatenate([bull, correction, recovery])

    df = gen_ohlcv(close, base_vol=200_000_000)
    return df


def main():
    np.random.seed(42)
    print(f"Generating synthetic data: {N_DAYS} days, {len(os.listdir(CACHE_DIR))} existing files")

    # VNI
    print("  Generating VNINDEX...")
    vni = gen_vni(N_DAYS)
    vni.to_parquet(os.path.join(CACHE_DIR, 'VNINDEX_VCI.parquet'), index=False)
    print(f"    ✓ VNI: {vni['close'].iloc[0]:.0f} → {vni['close'].iloc[-1]:.0f}")

    stocks_config = [
        # Trending up (8 stocks): VCB-like
        ('VCB',  'trending', 78000, 95000),
        ('FPT',  'trending', 95000, 145000),
        ('MWG',  'trending', 42000, 62000),
        ('HPG',  'trending', 23000, 30000),
        ('TCB',  'trending', 22000, 28000),
        ('MBB',  'trending', 18000, 24000),
        ('ACB',  'trending', 24000, 28000),
        ('CTG',  'trending', 30000, 38000),

        # Breakout (5 stocks)
        ('PNJ',  'breakout', 95000, 1.25),
        ('DGW',  'breakout', 38000, 1.30),
        ('FRT',  'breakout', 130000, 1.20),
        ('VND',  'breakout', 16000, 1.35),
        ('SSI',  'breakout', 28000, 1.22),

        # Declining (5)
        ('NVL',  'declining', 28000, 16000),
        ('PDR',  'declining', 22000, 14000),
        ('DXG',  'declining', 18000, 11000),
        ('KBC',  'declining', 30000, 24000),
        ('VRE',  'declining', 26000, 20000),

        # Sideway (7)
        ('VHM',  'volatile', 42000, 0.020),
        ('VIC',  'volatile', 45000, 0.022),
        ('VNM',  'volatile', 65000, 0.012),
        ('SAB',  'volatile', 55000, 0.015),
        ('GAS',  'volatile', 78000, 0.013),
        ('PLX',  'volatile', 38000, 0.018),
        ('POW',  'volatile', 12000, 0.018),

        # Volatile (5)
        ('NKG',  'volatile', 22000, 0.030),
        ('HSG',  'volatile', 18000, 0.028),
        ('DGC',  'volatile', 90000, 0.025),
        ('DCM',  'volatile', 28000, 0.025),
        ('DPM',  'volatile', 32000, 0.024),
    ]

    print(f"  Generating {len(stocks_config)} stocks...")
    for entry in stocks_config:
        sym, kind = entry[0], entry[1]
        if kind == 'trending':
            close = trending_stock(entry[2], entry[3], N_DAYS)
        elif kind == 'breakout':
            close = breakout_stock(entry[2], entry[3], N_DAYS)
        elif kind == 'declining':
            close = declining_stock(entry[2], entry[3], N_DAYS)
        else:  # volatile / sideway
            close = volatile_stock(entry[2], N_DAYS, vol=entry[3])

        df = gen_ohlcv(close, base_vol=500_000)
        df.to_parquet(os.path.join(CACHE_DIR, f'{sym}_KBS.parquet'), index=False)
        ret = (df['close'].iloc[-1] / df['close'].iloc[0] - 1) * 100
        print(f"    {sym} ({kind}): {df['close'].iloc[0]:,.0f} → {df['close'].iloc[-1]:,.0f} ({ret:+.1f}%)")

    print(f"\n✓ Done. {len(stocks_config)} stocks + VNI cached in {CACHE_DIR}")
    print("\nNow run:")
    print("  python sen_backtest_runner.py --compare")
    print("  python sen_backtest_runner.py --config baseline")


if __name__ == '__main__':
    main()
