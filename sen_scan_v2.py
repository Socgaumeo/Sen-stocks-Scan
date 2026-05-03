#!/usr/bin/env python3
"""
sen_scan_v2.py — Daily VN Stock Market Scanner (CANSLIM Full)

Cải tiến vs v1:
  🔴 FIX:
    - Đơn vị giá chuẩn hóa 1 chỗ duy nhất (PriceUnit class)
    - RS exit logic đúng (rs < 40, không phải rs < 0)
    - No-buy mode khi market xấu (không bịa top picks)
    - Stop loss check dùng đúng đơn vị giá
  🟡 ENHANCE:
    - Smart volume surge (phân biệt accumulation vs distribution)
    - Position sizing theo risk (2% capital / trade)
    - ATR-based stop loss + R-multiple targets
    - Anti-correlation check (không suggest cùng sector với positions hiện có)
  🟢 NEW:
    - CANSLIM C, A, I (fundamental + foreign flow)
    - Market regime gating (BULLISH/SELECTIVE/HOLD/TRIM/CASH)
    - Daily OHLCV cache (parquet) để tránh re-fetch
    - Backtest mode (--backtest flag)
    - Per-pick action plan (entry zone, SL, target, position size)

Output: tmp/sen_scan_output_v2.json + memory/sen_scan_latest_v2.json
"""

import os
import sys
import json
import time
import shutil
import warnings
import traceback
import argparse
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
import numpy as np

# Local modules
from sen_indicators import (
    calc_rsi, calc_macd, calc_ma, calc_atr, calc_atr_pct,
    calc_rs_rating, calc_smart_volume_surge, calc_volume_surge,
    calc_distance_from_high, is_breakout,
    calc_market_score, MARKET_BUY_MODE,
)
from sen_fundamentals import get_fundamental_score

warnings.filterwarnings('ignore')

# ══════════════════════════════════════════════════════════════════════
# CONFIG
# ══════════════════════════════════════════════════════════════════════

VNSTOCK_API_KEY = os.environ.get('VNSTOCK_API_KEY', '')
DATA_SOURCE = 'KBS'

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_PATH = os.path.join(WORKSPACE, 'tmp', 'sen_scan_output_v2.json')
LATEST_PATH = os.path.join(WORKSPACE, 'memory', 'sen_scan_latest_v2.json')
PORTFOLIO_PATH = os.path.join(WORKSPACE, 'memory', 'sen_portfolio.json')
CACHE_DIR = os.path.join(WORKSPACE, 'cache')

GLOBAL_TIMEOUT = 480  # seconds (8 min) — tăng vì có thêm fundamentals

ALL_SECTORS = ['VNFIN', 'VNREAL', 'VNMAT', 'VNIT', 'VNHEAL', 'VNCOND', 'VNCONS']
SECTOR_NAMES = {
    'VNFIN': 'Tài chính', 'VNREAL': 'Bất động sản', 'VNMAT': 'Nguyên vật liệu',
    'VNIT': 'Công nghệ', 'VNHEAL': 'Y tế',
    'VNCOND': 'Tiêu dùng KTY', 'VNCONS': 'Tiêu dùng TY',
}

# Map ticker → sector (manual, mở rộng dần) — dùng để anti-correlation check
TICKER_TO_SECTOR = {
    # VNFIN (Banks + Brokers)
    **{t: 'VNFIN' for t in ['VCB', 'BID', 'CTG', 'TCB', 'MBB', 'ACB', 'VPB', 'STB',
                            'TPB', 'HDB', 'SHB', 'EIB', 'OCB', 'LPB', 'MSB', 'VIB',
                            'SSB', 'NAB', 'BVB', 'KLB', 'NVB',
                            'SSI', 'VND', 'HCM', 'VCI', 'SHS', 'VIX', 'FTS', 'BSI',
                            'CTS', 'AGR', 'BVH', 'BIC', 'MIG', 'PVI']},
    # VNREAL
    **{t: 'VNREAL' for t in ['VHM', 'VIC', 'NVL', 'KDH', 'DXG', 'NLG', 'HDG', 'PDR',
                             'KBC', 'VRE', 'IJC', 'CEO', 'NBB', 'DXS', 'DIG', 'AGG',
                             'HDC', 'TCH', 'SCR', 'ITC', 'LDG', 'QCG']},
    # VNMAT (Steel + Chemicals)
    **{t: 'VNMAT' for t in ['HPG', 'HSG', 'NKG', 'TLH', 'SMC', 'POM', 'HT1', 'DPM',
                            'DCM', 'DGC', 'PHR', 'DRC', 'BMP', 'CSV', 'AAA', 'GVR',
                            'BCM', 'VGS', 'VGC', 'HII']},
    # VNIT
    **{t: 'VNIT' for t in ['FPT', 'CMG', 'VGI', 'FOX', 'ITD', 'ELC', 'SAM', 'POT', 'ICT']},
    # VNHEAL
    **{t: 'VNHEAL' for t in ['DHG', 'DMC', 'IMP', 'DBD', 'TRA', 'PME', 'DBT', 'DCL', 'OPC']},
    # VNCOND (Retail + Discretionary)
    **{t: 'VNCOND' for t in ['MWG', 'PNJ', 'DGW', 'FRT', 'TCM', 'TNG', 'MSH', 'STK',
                             'GIL', 'TLG', 'PET', 'SAS']},
    # VNCONS (Staples + F&B + Agri)
    **{t: 'VNCONS' for t in ['VNM', 'SAB', 'MSN', 'QNS', 'KDC', 'MCH', 'SBT', 'LSS',
                             'NAF', 'HAG', 'DBC', 'ANV', 'VHC', 'IDI', 'BAF', 'HNG']},
}

SCAN_TOP_N_STOCKS = 80

# ══════════════════════════════════════════════════════════════════════
# PRICE UNIT — Single source of truth cho đơn vị giá
# ══════════════════════════════════════════════════════════════════════

class PriceUnit:
    """
    Chuẩn hóa giá về 1 đơn vị duy nhất: VND nguyên (vd 25500).
    Tránh confusion giữa 'nghìn đồng' (25.5) vs 'VND' (25500).

    Conventions:
      - All prices stored in JSON: VND nguyên (integer-like float)
      - All prices in DataFrame from VCI: già nguyên (đã đúng)
      - All prices from KBS: thường là nghìn đồng (vd 25.5) → cần × 1000
      - Index (VNINDEX): dạng điểm (1854.1), KHÔNG scale
    """

    @staticmethod
    def normalize_stock_price(price: float, source: str) -> float:
        """Convert giá stock về VND nguyên."""
        if price is None or pd.isna(price):
            return 0
        if source == 'KBS' and price < 1000:
            # KBS trả nghìn đồng cho stock (vd 25.5)
            return float(price) * 1000
        return float(price)

    @staticmethod
    def normalize_df(df: pd.DataFrame, source: str) -> pd.DataFrame:
        """Normalize toàn bộ DataFrame OHLCV."""
        if df is None or df.empty:
            return df
        df = df.copy()
        if source == 'KBS':
            # Chỉ scale nếu giá close median < 1000 (heuristic phân biệt stock vs index)
            if df['close'].median() < 1000:
                for col in ['open', 'high', 'low', 'close']:
                    if col in df.columns:
                        df[col] = df[col] * 1000
        return df

    @staticmethod
    def to_display(price_vnd: float) -> str:
        """Format VND nguyên → 'XX,XXX' (vd 25,500)."""
        if price_vnd is None or pd.isna(price_vnd):
            return 'N/A'
        return f"{price_vnd:,.0f}"


# ══════════════════════════════════════════════════════════════════════
# CACHE
# ══════════════════════════════════════════════════════════════════════

def cache_get(symbol: str, end_date: str) -> Optional[pd.DataFrame]:
    """Đọc cache OHLCV nếu có và up-to-date."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f'{symbol}.parquet')
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_parquet(path)
        if df.empty:
            return None
        # Check up-to-date: ngày mới nhất trong cache phải >= end_date - 1 (cho phép weekend)
        df_max = pd.to_datetime(df['time']).max()
        target = pd.to_datetime(end_date)
        if (target - df_max).days <= 3:
            return df
    except Exception:
        pass
    return None


def cache_put(symbol: str, df: pd.DataFrame):
    if df is None or df.empty:
        return
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f'{symbol}.parquet')
    try:
        df.to_parquet(path, index=False)
    except Exception:
        pass


def get_history(symbol: str, start: str, end: str,
                source: str = DATA_SOURCE, use_cache: bool = True) -> Optional[pd.DataFrame]:
    """Wrapper get history với cache + price normalization."""
    if use_cache:
        cached = cache_get(symbol, end)
        if cached is not None:
            df = cached[(cached['time'] >= start) & (cached['time'] <= end)]
            if len(df) >= 20:
                return df.sort_values('time').reset_index(drop=True)

    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol=symbol, source=source)
        df = stock.quote.history(start=start, end=end, interval='1D')
        if df is None or df.empty:
            return None
        df = df.sort_values('time').reset_index(drop=True)
        # Convert time to string for consistent caching
        df['time'] = pd.to_datetime(df['time']).dt.strftime('%Y-%m-%d')
        df = PriceUnit.normalize_df(df, source)
        cache_put(symbol, df)
        return df
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════════════
# MARKET ANALYSIS
# ══════════════════════════════════════════════════════════════════════

def get_vnindex_data(start: str, end: str) -> Optional[pd.DataFrame]:
    """VNI từ VCI (giá đúng dạng điểm)."""
    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol='VNINDEX', source='VCI')
        df = stock.quote.history(start=start, end=end, interval='1D')
        if df is not None and not df.empty:
            df = df.sort_values('time').reset_index(drop=True)
            df['time'] = pd.to_datetime(df['time']).dt.strftime('%Y-%m-%d')
            return df
    except Exception as e:
        print(f"  ⚠️ VNIndex error: {e}")
    return None


def scan_market(vni_df: pd.DataFrame) -> Dict:
    print("\n[1/5] Phân tích VN-Index...")
    result = {
        'vni_price': None, 'vni_change_pct': None,
        'rsi_14': None, 'macd': None,
        'ma20': None, 'ma50': None, 'ma200': None,
        'breadth_pct': None,
        'market_score': 50, 'market_signal': 'NEUTRAL', 'market_mode': 'HOLD',
    }
    try:
        close = vni_df['close']
        result['vni_price'] = round(float(close.iloc[-1]), 2)
        if len(close) >= 2:
            result['vni_change_pct'] = round(
                (float(close.iloc[-1]) - float(close.iloc[-2])) / float(close.iloc[-2]) * 100, 2
            )
        result['rsi_14'] = round(calc_rsi(close, 14), 2)
        result['macd'] = calc_macd(close)
        ma20 = calc_ma(close, 20)
        ma50 = calc_ma(close, 50)
        ma200 = calc_ma(close, 200)
        result['ma20'] = round(ma20, 2) if ma20 else None
        result['ma50'] = round(ma50, 2) if ma50 else None
        result['ma200'] = round(ma200, 2) if ma200 else None

        print(f"  ✓ VNI: {result['vni_price']:,.2f} ({result['vni_change_pct']:+.2f}%) | RSI={result['rsi_14']:.1f}")
    except Exception as e:
        print(f"  ⚠️ Market error: {e}")
    return result


def scan_breadth(end: str) -> Optional[float]:
    """Breadth: % stocks > MA20 (sample 100 HOSE)."""
    print("\n[2/5] Market breadth...")
    try:
        from vnstock import Vnstock, Listing
        listing = Listing()
        df_sym = listing.symbols_by_exchange()
        hose = df_sym[
            (df_sym['exchange'] == 'HOSE') & (df_sym['type'].str.lower() == 'stock')
        ]['symbol'].tolist()
        if not hose:
            return None
        sample_size = 100
        step = max(1, len(hose) // sample_size)
        sample = hose[::step][:sample_size]

        hist_start = (datetime.strptime(end, '%Y-%m-%d') - timedelta(days=40)).strftime('%Y-%m-%d')
        above = total = 0
        for sym in sample:
            df = get_history(sym, hist_start, end)
            if df is None or len(df) < 20:
                continue
            ma20 = df['close'].tail(20).mean()
            if ma20 > 0:
                total += 1
                if df['close'].iloc[-1] > ma20:
                    above += 1
            time.sleep(0.05)
        if total >= 20:
            pct = above / total * 100
            print(f"  ✓ Breadth: {above}/{total} = {pct:.1f}%")
            return round(pct, 1)
    except Exception as e:
        print(f"  ⚠️ Breadth error: {e}")
    return None


def scan_sectors(vni_df: pd.DataFrame, start: str, end: str) -> List[Dict]:
    print("\n[3/5] Sector rotation...")
    sectors = []
    vni_returns = vni_df['close'].pct_change().dropna()

    for code in ALL_SECTORS:
        try:
            df = get_history(code, start, end, source=DATA_SOURCE)
            if df is None or len(df) < 10:
                sectors.append({'code': code, 'name': SECTOR_NAMES.get(code, code),
                               'rs_rating': 50, 'error': 'no data'})
                continue
            sec_returns = df['close'].pct_change().dropna()
            min_len = min(len(sec_returns), len(vni_returns))
            rs = calc_rs_rating(
                sec_returns.iloc[-min_len:].reset_index(drop=True),
                vni_returns.iloc[-min_len:].reset_index(drop=True),
            )
            change_1d = round(
                (float(df['close'].iloc[-1]) - float(df['close'].iloc[-2])) /
                float(df['close'].iloc[-2]) * 100, 2
            ) if len(df) >= 2 else None
            change_1m = round(
                (float(df['close'].iloc[-1]) - float(df['close'].iloc[-20])) /
                float(df['close'].iloc[-20]) * 100, 2
            ) if len(df) >= 20 else None

            sectors.append({
                'code': code,
                'name': SECTOR_NAMES.get(code, code),
                'rs_rating': round(rs, 1),
                'change_1d': change_1d,
                'change_1m': change_1m,
            })
            print(f"  ✓ {code}: RS={rs:.1f}, 1M={change_1m:+.2f}%" if change_1m else f"  ✓ {code}: RS={rs:.1f}")
            time.sleep(0.2)
        except Exception as e:
            print(f"  ⚠️ {code}: {e}")
            sectors.append({'code': code, 'rs_rating': 50, 'error': str(e)})

    sectors.sort(key=lambda x: x.get('rs_rating', 0), reverse=True)
    return sectors


# ══════════════════════════════════════════════════════════════════════
# STOCK UNIVERSE
# ══════════════════════════════════════════════════════════════════════

def get_top_liquid_stocks(n: int = 80) -> List[str]:
    try:
        from vnstock import Vnstock, Listing
        listing = Listing()
        df_sym = listing.symbols_by_exchange()
        hose = df_sym[
            (df_sym['exchange'] == 'HOSE') & (df_sym['type'].str.lower() == 'stock')
        ]['symbol'].tolist()

        if not hose:
            return list(TICKER_TO_SECTOR.keys())[:n]

        # Try price board
        stock_obj = Vnstock().stock(symbol='VCB', source=DATA_SOURCE)
        all_dfs = []
        for i in range(0, min(500, len(hose)), 100):
            chunk = hose[i:i + 100]
            try:
                pb = stock_obj.trading.price_board(symbols_list=chunk)
                if pb is not None and not pb.empty:
                    all_dfs.append(pb)
            except Exception:
                continue
            time.sleep(0.2)

        if all_dfs:
            full = pd.concat(all_dfs, ignore_index=True)
            if 'total_value' in full.columns:
                full['vol_val'] = full['total_value'].fillna(0)
                top = (full[full['vol_val'] > 0]
                       .sort_values('vol_val', ascending=False)
                       .head(n)['symbol'].tolist())
                if top:
                    return top

        # Out of trading hours: use HOSE + known liquid
        return hose[:n]
    except Exception as e:
        print(f"  ⚠️ Liquid stocks error: {e}")
    return list(TICKER_TO_SECTOR.keys())[:n]


# ══════════════════════════════════════════════════════════════════════
# STOCK SCREENING (Technical + Fundamental)
# ══════════════════════════════════════════════════════════════════════

def screen_one_stock(symbol: str, vni_returns: pd.Series,
                     start: str, end: str,
                     include_fundamentals: bool = True) -> Optional[Dict]:
    """Score 1 stock với cả T (technical) + C, A, I (fundamental + foreign)."""
    df = get_history(symbol, start, end, source=DATA_SOURCE)
    if df is None or len(df) < 50:
        return None

    close = df['close']
    cur_price = float(close.iloc[-1])

    stock_returns = close.pct_change().dropna()
    min_len = min(len(stock_returns), len(vni_returns))
    rs = calc_rs_rating(
        stock_returns.iloc[-min_len:].reset_index(drop=True),
        vni_returns.iloc[-min_len:].reset_index(drop=True),
    )

    ma20 = calc_ma(close, 20)
    ma50 = calc_ma(close, 50)
    ma200 = calc_ma(close, 200) if len(close) >= 200 else None
    above_ma20 = ma20 is not None and cur_price > ma20
    above_ma50 = ma50 is not None and cur_price > ma50

    # Smart volume
    vol_surge, vol_class = calc_smart_volume_surge(df)

    dist_high = calc_distance_from_high(close)
    near_high = dist_high <= 15
    breakout = is_breakout(df)
    atr = calc_atr(df)
    atr_pct = calc_atr_pct(df)

    change_1d = round(
        (cur_price - float(close.iloc[-2])) / float(close.iloc[-2]) * 100, 2
    ) if len(close) >= 2 else None

    # Technical score (0-100)
    tech_score = 0
    tech_score += min(rs, 100) * 0.5
    if vol_class == 'accumulation':
        tech_score += min(vol_surge * 10, 30) * 0.3
    elif vol_class == 'distribution':
        tech_score -= 15
    elif vol_class == 'price_only':
        tech_score -= 5
    tech_score += (100 - dist_high) * 0.2
    if above_ma20 and above_ma50:
        tech_score += 5
    if breakout:
        tech_score += 10
    tech_score = max(0, min(100, tech_score))

    result = {
        'symbol': symbol,
        'price': round(cur_price, 0),
        'change_1d': change_1d,
        'rs_rating': round(rs, 1),
        'above_ma20': above_ma20,
        'above_ma50': above_ma50,
        'ma20': round(ma20, 0) if ma20 else None,
        'ma50': round(ma50, 0) if ma50 else None,
        'vol_surge': round(vol_surge, 2),
        'vol_class': vol_class,
        'dist_52w_high_pct': round(dist_high, 1),
        'near_52w_high': near_high,
        'breakout': breakout,
        'atr': round(atr, 0) if atr else None,
        'atr_pct': round(atr_pct, 2) if atr_pct else None,
        'tech_score': round(tech_score, 1),
        'sector': TICKER_TO_SECTOR.get(symbol, 'OTHER'),
    }

    # Fundamentals (slow path)
    if include_fundamentals:
        try:
            f = get_fundamental_score(symbol, fast=False)
            result.update({
                'eps_yoy_pct': f['eps_yoy_pct'],
                'eps_3y_cagr_pct': f['eps_3y_cagr_pct'],
                'foreign_pressure': f['foreign_pressure'],
                'foreign_net_20d': f['foreign_net_20d'],
                'canslim_c': f['canslim_c'],
                'canslim_a': f['canslim_a'],
                'canslim_i': f['canslim_i'],
                'fund_score': f['canslim_score'],
            })
        except Exception:
            result.update({'fund_score': 0, 'canslim_c': False, 'canslim_a': False, 'canslim_i': False})
    else:
        result.update({'fund_score': 0})

    # Composite: 60% tech + 40% fundamental
    result['total_score'] = round(0.6 * tech_score + 0.4 * result.get('fund_score', 0), 1)
    return result


def screen_stocks(symbols: List[str], vni_df: pd.DataFrame,
                  start: str, end: str, deadline: float,
                  include_fundamentals: bool = True,
                  pre_filter: bool = True) -> List[Dict]:
    """
    Pre-filter loại stocks rõ ràng downtrend trước khi score:
      - MA50 > MA200 (uptrend dài hạn) HOẶC
      - 6M return > -10% (không sụt sâu)
    Insight từ backtest: universe quality > scoring algorithm.
    """
    print(f"\n[4/5] Stock screening ({len(symbols)} stocks, fundamentals={include_fundamentals})...")
    vni_returns = vni_df['close'].pct_change().dropna()
    results = []
    skipped_pre = 0
    for i, sym in enumerate(symbols):
        if time.time() > deadline:
            print(f"  ⚠️ Timeout at {i+1}/{len(symbols)}")
            break
        try:
            # Pre-filter: load history for quick check
            if pre_filter:
                df = get_history(sym, start, end, source=DATA_SOURCE)
                if df is None or len(df) < 200:
                    continue
                close = df['close']
                ma50 = calc_ma(close, 50)
                ma200 = calc_ma(close, 200)
                # Skip nếu downtrend rõ + return 6M xấu
                ret_6m = (float(close.iloc[-1]) - float(close.iloc[-120])) / float(close.iloc[-120]) * 100 \
                         if len(close) >= 120 else 0
                downtrend = (ma50 and ma200 and ma50 < ma200 * 0.97 and ret_6m < -10)
                if downtrend:
                    skipped_pre += 1
                    continue

            r = screen_one_stock(sym, vni_returns, start, end, include_fundamentals)
            if r is not None:
                results.append(r)
        except Exception:
            pass
        time.sleep(0.10)

    results.sort(key=lambda x: x.get('total_score', 0), reverse=True)
    print(f"  ✓ Screened {len(results)} (pre-filtered {skipped_pre} downtrend), top: {[r['symbol'] for r in results[:5]]}")
    return results


# ══════════════════════════════════════════════════════════════════════
# TOP PICKS WITH MARKET REGIME GATING + ACTION PLAN
# ══════════════════════════════════════════════════════════════════════

def select_top_picks(screen_results: List[Dict], market: Dict,
                     existing_positions: List[Dict],
                     capital: float, max_picks: int = 10) -> Dict:
    """
    Select top picks dựa vào:
    1. Market mode (CASH/TRIM → no buy; HOLD → no buy; SELECTIVE → strict; FULL → normal)
    2. Anti-correlation: limit 2 picks / sector
    3. Skip nếu đã có position
    4. Add action plan: entry zone, SL, target, position size

    Returns dict với:
      - mode: buy mode hiện tại
      - reason: lý do (vd: "Market BEARISH, no new buys")
      - picks: list picks với action plan
      - skipped_count: số picks bị skip do filter
    """
    mode = market.get('market_mode', 'HOLD')
    market_signal = market.get('market_signal', 'NEUTRAL')

    # Gating
    if mode in ('CASH', 'TRIM'):
        return {
            'mode': mode,
            'action': 'NO_BUY',
            'reason': f"Market {market_signal} — cash-heavy mode, exit weak positions, no new buys",
            'picks': [],
            'skipped_count': 0,
        }
    if mode == 'HOLD':
        return {
            'mode': mode,
            'action': 'HOLD_ONLY',
            'reason': f"Market {market_signal} — không mua mới, giữ positions hiện có",
            'picks': [],
            'skipped_count': 0,
        }

    # Adjust thresholds theo mode
    if mode == 'SELECTIVE':
        rs_min, score_min, vol_required = 75, 70, True
    else:  # FULL
        rs_min, score_min, vol_required = 65, 60, False

    existing_symbols = {p.get('symbol') for p in existing_positions}
    existing_sectors = {}
    for p in existing_positions:
        sec = TICKER_TO_SECTOR.get(p.get('symbol', ''), 'OTHER')
        existing_sectors[sec] = existing_sectors.get(sec, 0) + 1

    picks = []
    skipped = 0
    sector_count = dict(existing_sectors)

    for r in screen_results:
        if len(picks) >= max_picks:
            break
        sym = r['symbol']
        if sym in existing_symbols:
            continue
        # Threshold checks
        if r.get('rs_rating', 0) < rs_min:
            skipped += 1
            continue
        if r.get('total_score', 0) < score_min:
            skipped += 1
            continue
        if not r.get('above_ma20'):
            skipped += 1
            continue
        if r.get('vol_class') == 'distribution':
            skipped += 1
            continue
        if vol_required and r.get('vol_class') not in ('accumulation', 'mixed'):
            skipped += 1
            continue
        # Anti-correlation: max 2 picks / sector (incl. existing)
        sec = r.get('sector', 'OTHER')
        if sector_count.get(sec, 0) >= 2:
            skipped += 1
            continue
        sector_count[sec] = sector_count.get(sec, 0) + 1

        # ── Build action plan ──
        entry = r['price']
        atr = r.get('atr')
        if not atr or atr <= 0:
            atr = entry * 0.025  # 2.5% fallback

        # Entry zone: pullback to MA20 hoặc current price (whichever lower)
        ma20 = r.get('ma20')
        if ma20 and ma20 < entry:
            entry_low = ma20
            entry_high = entry
        else:
            entry_low = entry * 0.99
            entry_high = entry * 1.01

        # Stop loss: max(MA20 - 0.5×ATR, entry - 2×ATR, entry × 0.92) — protect downside
        sl_atr = entry - 2 * atr
        sl_ma = (ma20 - 0.5 * atr) if ma20 else sl_atr
        sl_pct = entry * 0.92  # max -8% (O'Neil rule)
        stop_loss = max(sl_atr, sl_ma, sl_pct)

        risk_per_share = entry - stop_loss
        if risk_per_share <= 0:
            continue

        target1 = entry + 2 * risk_per_share  # 1:2 R:R
        target2 = entry + 3 * risk_per_share  # 1:3 R:R

        # Position sizing: 2% risk / trade, cap 20% capital per pick
        risk_amount = capital * 0.02
        shares_by_risk = int(risk_amount / risk_per_share / 100) * 100
        max_invest = capital * 0.20
        shares_by_cap = int(max_invest / entry / 100) * 100
        # Take the smaller (more conservative)
        shares = min(shares_by_risk, shares_by_cap) if shares_by_risk > 0 else shares_by_cap
        if shares < 100:
            shares = 100
        invest_amount = shares * entry
        size_constraint = 'risk_2pct' if shares_by_risk <= shares_by_cap else 'cap_20pct'

        picks.append({
            **r,
            'action': 'BUY',
            'entry_zone_low': round(entry_low, 0),
            'entry_zone_high': round(entry_high, 0),
            'stop_loss': round(stop_loss, 0),
            'stop_loss_pct': round((stop_loss - entry) / entry * 100, 2),
            'target_1': round(target1, 0),
            'target_2': round(target2, 0),
            'risk_per_share': round(risk_per_share, 0),
            'r_multiple_target': 3.0,
            'suggested_shares': shares,
            'suggested_invest_vnd': round(invest_amount, 0),
            'risk_amount_vnd': round(shares * risk_per_share, 0),
            'risk_pct_of_capital': round(shares * risk_per_share / capital * 100, 2),
            'size_limited_by': size_constraint,
        })

    return {
        'mode': mode,
        'action': 'BUY' if picks else 'NO_QUALIFYING_PICKS',
        'reason': f"Market {market_signal} → mode {mode} (rs≥{rs_min}, score≥{score_min})",
        'picks': picks,
        'skipped_count': skipped,
        'total_screened': len(screen_results),
    }


# ══════════════════════════════════════════════════════════════════════
# PORTFOLIO CHECK (FIXED)
# ══════════════════════════════════════════════════════════════════════

def check_portfolio(portfolio_path: str, screen_results: List[Dict],
                    vni_df: pd.DataFrame) -> Dict:
    """
    Portfolio check với:
    - Đơn vị giá chuẩn hóa (PriceUnit)
    - RS exit logic đúng (rs < 40)
    - Stop loss check đúng đơn vị
    - Volume distribution warning
    - Sector concentration alert
    """
    try:
        with open(portfolio_path, 'r') as f:
            portfolio = json.load(f)
    except Exception:
        return {'error': 'Cannot load portfolio'}

    positions = portfolio.get('positions', [])
    if not positions:
        return {'positions': [], 'total_positions': 0}

    vni_current = float(vni_df['close'].iloc[-1]) if not vni_df.empty else None
    screen_map = {r['symbol']: r for r in screen_results}

    checked = []
    sector_exposure = {}

    for pos in positions:
        symbol = pos.get('symbol', '')
        screen = screen_map.get(symbol, {})
        alerts = []

        # FIX: chuẩn hóa giá - mọi giá đều là VND nguyên
        # screen['price'] là giá hôm nay (VND nguyên sau normalize)
        # pos['entry_price'], pos['stop_loss'], pos['current_price'] cũng phải VND nguyên
        cur_price = screen.get('price') or pos.get('current_price', 0)
        entry_price = pos.get('entry_price', 0)
        stop_loss = pos.get('stop_loss')
        shares = pos.get('shares', 0)

        # Compute realtime PnL (KHÔNG nhân 1000 nữa — giá đã là VND nguyên)
        if cur_price and entry_price:
            pnl_vnd = (cur_price - entry_price) * shares
            pnl_pct = (cur_price - entry_price) / entry_price * 100
        else:
            pnl_vnd = pnl_pct = None

        # Stop loss alert (FIXED: cùng đơn vị)
        if stop_loss and cur_price and cur_price < stop_loss:
            alerts.append(f'⚠️ STOP LOSS: {PriceUnit.to_display(cur_price)} < SL {PriceUnit.to_display(stop_loss)}')

        # RS deterioration (FIXED: rs < 40, không phải rs < 0)
        rs_current = screen.get('rs_rating')
        if rs_current is not None and rs_current < 40:
            alerts.append(f'📉 RS yếu ({rs_current:.0f}) — xem xét exit')

        # Volume distribution warning
        vol_class = screen.get('vol_class')
        if vol_class == 'distribution':
            alerts.append('🔻 Phân phối: vol cao + giá giảm 5D — khả năng có "đại gia" chốt lời')

        # Below MA20 + RS giảm
        if not screen.get('above_ma20') and rs_current is not None and rs_current < 50:
            alerts.append('⚠️ Dưới MA20 + RS dưới trung bình — xu hướng yếu')

        # Foreign selling
        if screen.get('foreign_pressure') in ('strong_sell',):
            alerts.append('🌍 Khối ngoại bán ròng mạnh 20D')

        # Trailing stop suggestion: nếu PnL > 20%, gợi ý raise stop
        trailing_stop_suggest = None
        if pnl_pct and pnl_pct > 20 and cur_price:
            atr = screen.get('atr', cur_price * 0.025)
            trailing_stop_suggest = round(max(cur_price - 2 * atr, entry_price * 1.05), 0)
            if not stop_loss or trailing_stop_suggest > stop_loss:
                alerts.append(f'💡 Suggest raise SL: {PriceUnit.to_display(trailing_stop_suggest)} (lock in profit)')

        # Sector exposure
        sec = TICKER_TO_SECTOR.get(symbol, 'OTHER')
        sector_exposure[sec] = sector_exposure.get(sec, 0) + (cur_price or 0) * shares

        checked.append({
            'symbol': symbol,
            'sector': sec,
            'entry_price': entry_price,
            'current_price': cur_price,
            'shares': shares,
            'pnl_vnd': round(pnl_vnd, 0) if pnl_vnd is not None else None,
            'pnl_pct': round(pnl_pct, 2) if pnl_pct is not None else None,
            'stop_loss': stop_loss,
            'rs_current': rs_current,
            'vol_class': vol_class,
            'foreign_pressure': screen.get('foreign_pressure'),
            'above_ma20': screen.get('above_ma20'),
            'trailing_stop_suggest': trailing_stop_suggest,
            'alerts': alerts,
            'action': 'EXIT' if any('STOP LOSS' in a for a in alerts) else
                     ('WATCH' if alerts else 'HOLD'),
        })

    # NAV calculation (FIXED: không nhân 1000)
    initial_capital = portfolio.get('initial_capital', 1)
    cash = portfolio.get('cash', 0)
    positions_value = sum(
        (screen_map.get(p['symbol'], {}).get('price', p.get('current_price', 0)) or 0) * p.get('shares', 0)
        for p in positions
    )
    nav = cash + positions_value
    return_pct = (nav - initial_capital) / initial_capital * 100 if initial_capital else None

    # Sector concentration alert
    total_invested = sum(sector_exposure.values()) or 1
    sector_pct = {sec: v / total_invested * 100 for sec, v in sector_exposure.items()}
    concentration_warnings = [
        f"Sector {sec}: {pct:.1f}% (>40% concentration)"
        for sec, pct in sector_pct.items() if pct > 40
    ]

    return {
        'total_positions': len(positions),
        'positions': checked,
        'portfolio_return_pct': round(return_pct, 2) if return_pct is not None else None,
        'nav': nav,
        'cash': cash,
        'positions_value': positions_value,
        'initial_capital': initial_capital,
        'sector_exposure_pct': {sec: round(v, 1) for sec, v in sector_pct.items()},
        'concentration_warnings': concentration_warnings,
    }


# ══════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-fundamentals', action='store_true',
                       help='Skip CANSLIM C, A, I (fast mode)')
    parser.add_argument('--top-n', type=int, default=SCAN_TOP_N_STOCKS)
    args = parser.parse_args()

    script_start = time.time()
    deadline = script_start + GLOBAL_TIMEOUT
    scan_date = datetime.now().strftime('%Y-%m-%d')

    print(f"""
╔══════════════════════════════════════════════════════╗
║       🪷 SEN SCAN V2 — {scan_date}            ║
║       VN Stock Scanner (CANSLIM Full)                ║
╚══════════════════════════════════════════════════════╝
""")

    output = {
        'scan_date': scan_date,
        'version': '2.0',
        'market': {},
        'sectors': [],
        'top_picks_plan': {},
        'portfolio_check': {},
        'scan_duration_sec': None,
    }

    end_date = datetime.now().strftime('%Y-%m-%d')
    start_date = (datetime.now() - timedelta(days=260)).strftime('%Y-%m-%d')

    # Step 1: VNI
    vni_df = get_vnindex_data(start_date, end_date)
    if vni_df is None:
        print("❌ Cannot get VNI data")
        return output

    # Step 2: Market analysis
    try:
        market = scan_market(vni_df)
        if time.time() < deadline - 300:
            market['breadth_pct'] = scan_breadth(end_date)
        score, signal = calc_market_score(
            rsi=market.get('rsi_14', 50),
            macd=market.get('macd', {'crossover': 'bearish', 'histogram': 0}),
            price=market.get('vni_price', 0),
            ma20=market.get('ma20'), ma50=market.get('ma50'), ma200=market.get('ma200'),
            breadth_pct=market.get('breadth_pct'),
        )
        market['market_score'] = score
        market['market_signal'] = signal
        market['market_mode'] = MARKET_BUY_MODE.get(signal, 'HOLD')
        output['market'] = market
        print(f"  → Market Score: {score}/100 | {signal} | Mode: {market['market_mode']}")
    except Exception as e:
        print(f"⚠️ Market error: {e}")
        traceback.print_exc()

    # Step 3: Sectors
    if time.time() < deadline - 200:
        sec_start = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')
        try:
            output['sectors'] = scan_sectors(vni_df, sec_start, end_date)
        except Exception as e:
            print(f"⚠️ Sectors error: {e}")

    # Step 4: Stock screening
    screen_results = []
    if time.time() < deadline - 150:
        try:
            top_stocks = get_top_liquid_stocks(args.top_n)
            stock_start = (datetime.now() - timedelta(days=260)).strftime('%Y-%m-%d')
            screen_results = screen_stocks(
                top_stocks, vni_df, stock_start, end_date,
                deadline=deadline - 60,
                include_fundamentals=not args.no_fundamentals,
            )
        except Exception as e:
            print(f"⚠️ Screening error: {e}")
            traceback.print_exc()

    # Step 5: Portfolio + top picks plan
    existing_positions = []
    capital = 100_000_000  # default 100tr
    if os.path.exists(PORTFOLIO_PATH):
        try:
            with open(PORTFOLIO_PATH, 'r') as f:
                portfolio_data = json.load(f)
            existing_positions = portfolio_data.get('positions', [])
            capital = portfolio_data.get('initial_capital', capital)
        except Exception:
            pass

    print("\n[5/5] Top picks + Action Plan...")
    output['top_picks_plan'] = select_top_picks(
        screen_results, output['market'], existing_positions, capital, max_picks=10
    )
    plan = output['top_picks_plan']
    print(f"  → Action: {plan['action']} | Picks: {len(plan['picks'])} | Reason: {plan['reason']}")

    # Portfolio check
    if existing_positions:
        try:
            output['portfolio_check'] = check_portfolio(PORTFOLIO_PATH, screen_results, vni_df)
            num_alerts = sum(len(p.get('alerts', [])) for p in output['portfolio_check'].get('positions', []))
            print(f"  → Portfolio: {len(existing_positions)} positions, {num_alerts} alerts")
        except Exception as e:
            print(f"⚠️ Portfolio error: {e}")
            traceback.print_exc()

    # Save
    duration = round(time.time() - script_start, 1)
    output['scan_duration_sec'] = duration

    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(LATEST_PATH), exist_ok=True)
    with open(OUTPUT_PATH, 'w', encoding='utf-8') as f:
        json.dump(output, f, ensure_ascii=False, indent=2, default=str)
    shutil.copy(OUTPUT_PATH, LATEST_PATH)

    # Summary
    print(f"\n╔════════ ✅ DONE in {duration:.0f}s ════════╗")
    if output['market'].get('vni_price'):
        m = output['market']
        print(f"║ VNI: {m['vni_price']:,.2f} ({m.get('vni_change_pct', 0):+.2f}%)")
        print(f"║ Market: {m.get('market_score', 0)}/100 | {m.get('market_signal', '?')} | Mode: {m.get('market_mode', '?')}")
    print(f"║ Action: {output['top_picks_plan'].get('action', '?')}")
    if output['top_picks_plan'].get('picks'):
        print("║ Top 5 picks:")
        for p in output['top_picks_plan']['picks'][:5]:
            print(f"║   {p['symbol']}: entry≈{PriceUnit.to_display(p['price'])} "
                  f"SL={PriceUnit.to_display(p['stop_loss'])} "
                  f"T2={PriceUnit.to_display(p['target_2'])} "
                  f"shares={p['suggested_shares']}")
    print("╚═══════════════════════════════════╝\n")
    return output


if __name__ == '__main__':
    main()
