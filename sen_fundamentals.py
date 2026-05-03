"""
sen_fundamentals.py — CANSLIM C, A, I components
- C: Current Quarterly Earnings (EPS YoY ≥25%)
- A: Annual Earnings (3-year EPS growth ≥25%)
- I: Institutional Sponsorship (proxy: foreign net buy)
"""

from typing import Dict, Optional
from datetime import datetime, timedelta
import pandas as pd
import numpy as np


# ──────────────────────────────────────────────────────────────────────
# QUARTERLY EARNINGS (C)
# ──────────────────────────────────────────────────────────────────────

def get_quarterly_earnings(symbol: str) -> Optional[pd.DataFrame]:
    """
    Lấy income statement quarterly từ vnstock.
    Return DataFrame với cột chuẩn hóa: ['period', 'eps', 'net_income', 'revenue']
    hoặc None nếu fail.
    """
    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol=symbol, source='VCI')
        df = stock.finance.income_statement(period='quarter', lang='en', dropna=True)
        if df is None or df.empty:
            return None

        # vnstock columns vary by version — chuẩn hóa linh hoạt
        df = df.copy()
        cols_lower = {c.lower(): c for c in df.columns}

        # Tìm cột EPS
        eps_col = None
        for key in ['eps', 'basic_eps', 'eps_basic', 'earningspershare']:
            if key in cols_lower:
                eps_col = cols_lower[key]
                break

        # Tìm cột net income
        ni_col = None
        for key in ['net_profit', 'net_income', 'netprofit', 'profit_after_tax', 'pat']:
            if key in cols_lower:
                ni_col = cols_lower[key]
                break

        # Tìm cột revenue
        rev_col = None
        for key in ['revenue', 'net_revenue', 'sales', 'total_revenue']:
            if key in cols_lower:
                rev_col = cols_lower[key]
                break

        # Tìm cột period
        period_col = None
        for key in ['yearreport', 'year_report', 'year']:
            if key in cols_lower:
                period_col = cols_lower[key]
                break

        result_data = {}
        if period_col:
            result_data['year'] = df[period_col]
        if 'lengthreport' in cols_lower:
            result_data['quarter'] = df[cols_lower['lengthreport']]
        if eps_col:
            result_data['eps'] = pd.to_numeric(df[eps_col], errors='coerce')
        if ni_col:
            result_data['net_income'] = pd.to_numeric(df[ni_col], errors='coerce')
        if rev_col:
            result_data['revenue'] = pd.to_numeric(df[rev_col], errors='coerce')

        if not result_data:
            return None

        result = pd.DataFrame(result_data)
        return result.head(20)  # ~5 năm gần nhất

    except Exception as e:
        return None


def calc_eps_growth_yoy(symbol: str) -> Dict:
    """
    Tính EPS growth quarterly YoY (C trong CANSLIM).
    Trả:
      - eps_yoy_pct: % growth quý gần nhất vs cùng kỳ năm trước
      - net_income_yoy_pct: % growth net income (fallback nếu EPS thiếu)
      - revenue_yoy_pct: % growth doanh thu
      - canslim_c: True nếu EPS YoY ≥ 25%
      - eps_acceleration: True nếu Q gần nhất > Q trước (tăng tốc)
    """
    result = {
        'eps_yoy_pct': None,
        'net_income_yoy_pct': None,
        'revenue_yoy_pct': None,
        'canslim_c': False,
        'eps_acceleration': False,
        'data_available': False,
    }

    df = get_quarterly_earnings(symbol)
    if df is None or len(df) < 5:
        return result

    result['data_available'] = True

    # Compare Q gần nhất với Q cùng kỳ năm trước (4 quý trước)
    def yoy_growth(series, lag=4):
        if series.isna().all() or len(series) < lag + 1:
            return None
        cur = series.iloc[0]
        prev = series.iloc[lag]
        if pd.isna(cur) or pd.isna(prev) or prev == 0:
            return None
        # Nếu prev âm: growth không có nghĩa, return None
        if prev < 0:
            return None
        return float((cur - prev) / abs(prev) * 100)

    if 'eps' in df.columns:
        result['eps_yoy_pct'] = yoy_growth(df['eps'])
    if 'net_income' in df.columns:
        result['net_income_yoy_pct'] = yoy_growth(df['net_income'])
    if 'revenue' in df.columns:
        result['revenue_yoy_pct'] = yoy_growth(df['revenue'])

    # CANSLIM C: ưu tiên EPS, fallback net_income
    growth = result['eps_yoy_pct'] if result['eps_yoy_pct'] is not None else result['net_income_yoy_pct']
    if growth is not None and growth >= 25:
        result['canslim_c'] = True

    # Acceleration: so sánh QoQ growth
    if 'eps' in df.columns and len(df) >= 5:
        try:
            yoy_q0 = yoy_growth(df['eps'], 4)
            yoy_q1 = yoy_growth(df['eps'].iloc[1:].reset_index(drop=True), 4) if len(df) >= 6 else None
            if yoy_q0 is not None and yoy_q1 is not None and yoy_q0 > yoy_q1:
                result['eps_acceleration'] = True
        except Exception:
            pass

    return result


# ──────────────────────────────────────────────────────────────────────
# ANNUAL EARNINGS (A)
# ──────────────────────────────────────────────────────────────────────

def get_annual_earnings(symbol: str) -> Optional[pd.DataFrame]:
    """Annual income statement, ~5 năm."""
    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol=symbol, source='VCI')
        df = stock.finance.income_statement(period='year', lang='en', dropna=True)
        if df is None or df.empty:
            return None

        cols_lower = {c.lower(): c for c in df.columns}
        eps_col = next((cols_lower[k] for k in ['eps', 'basic_eps'] if k in cols_lower), None)
        ni_col = next((cols_lower[k] for k in ['net_profit', 'net_income', 'profit_after_tax']
                       if k in cols_lower), None)

        out = pd.DataFrame()
        if eps_col:
            out['eps'] = pd.to_numeric(df[eps_col], errors='coerce')
        if ni_col:
            out['net_income'] = pd.to_numeric(df[ni_col], errors='coerce')

        return out.head(5) if not out.empty else None
    except Exception:
        return None


def calc_annual_growth(symbol: str) -> Dict:
    """
    A trong CANSLIM: 3-year EPS growth ≥ 25% CAGR.
    """
    result = {
        'eps_3y_cagr_pct': None,
        'eps_3y_consistent': False,  # tăng đều cả 3 năm
        'canslim_a': False,
    }

    df = get_annual_earnings(symbol)
    if df is None or 'eps' not in df.columns or len(df) < 4:
        return result

    eps = df['eps'].dropna()
    if len(eps) < 4:
        return result

    # 3-year CAGR: từ năm gần nhất so với 3 năm trước
    cur = eps.iloc[0]
    prev3 = eps.iloc[3]
    if pd.isna(cur) or pd.isna(prev3) or prev3 <= 0:
        return result

    cagr = ((cur / prev3) ** (1/3) - 1) * 100
    result['eps_3y_cagr_pct'] = float(cagr)

    # Consistent: mỗi năm đều > năm trước
    eps_recent_4 = eps.head(4).values
    consistent = all(eps_recent_4[i] > eps_recent_4[i+1] for i in range(3)
                     if not pd.isna(eps_recent_4[i]) and not pd.isna(eps_recent_4[i+1]))
    result['eps_3y_consistent'] = bool(consistent)

    if cagr >= 25:
        result['canslim_a'] = True

    return result


# ──────────────────────────────────────────────────────────────────────
# INSTITUTIONAL SPONSORSHIP (I) — proxy: foreign net buy
# ──────────────────────────────────────────────────────────────────────

def calc_foreign_flow(symbol: str, days: int = 20) -> Dict:
    """
    Foreign net buy/sell = proxy cho I (institutional) ở thị trường VN.
    Returns:
      - net_buy_value_20d: tổng giá trị mua ròng 20D (VND)
      - net_buy_days_pct: % phiên mua ròng / 20D
      - foreign_pressure: 'strong_buy', 'buy', 'neutral', 'sell', 'strong_sell'
      - canslim_i: True nếu strong_buy or buy
    """
    result = {
        'net_buy_value_20d': None,
        'net_buy_days_pct': None,
        'foreign_pressure': 'unknown',
        'canslim_i': False,
        'data_available': False,
    }

    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol=symbol, source='VCI')

        # vnstock có method foreign trade — thử nhiều API path
        end = datetime.now().strftime('%Y-%m-%d')
        start = (datetime.now() - timedelta(days=days * 2)).strftime('%Y-%m-%d')

        df = None
        # Try path 1: trading.foreign_trade
        try:
            df = stock.trading.foreign_trade(start=start, end=end)
        except Exception:
            pass

        # Try path 2: history with foreign columns (some sources)
        if df is None or df.empty:
            try:
                hist = stock.quote.history(start=start, end=end, interval='1D')
                if hist is not None and 'foreign_buy_volume' in hist.columns:
                    df = hist
            except Exception:
                pass

        if df is None or df.empty:
            return result

        result['data_available'] = True

        # Chuẩn hóa cột
        cols_lower = {c.lower(): c for c in df.columns}
        buy_val_col = next((cols_lower[k] for k in
                           ['foreign_buy_value', 'fb_value', 'buy_value']
                           if k in cols_lower), None)
        sell_val_col = next((cols_lower[k] for k in
                            ['foreign_sell_value', 'fs_value', 'sell_value']
                            if k in cols_lower), None)
        net_val_col = next((cols_lower[k] for k in
                           ['net_value', 'foreign_net_value', 'net_buy_value']
                           if k in cols_lower), None)

        df_recent = df.tail(days)

        if net_val_col:
            net_series = pd.to_numeric(df_recent[net_val_col], errors='coerce').fillna(0)
        elif buy_val_col and sell_val_col:
            buy = pd.to_numeric(df_recent[buy_val_col], errors='coerce').fillna(0)
            sell = pd.to_numeric(df_recent[sell_val_col], errors='coerce').fillna(0)
            net_series = buy - sell
        else:
            return result

        result['net_buy_value_20d'] = float(net_series.sum())
        net_days = (net_series > 0).sum()
        total_days = len(net_series)
        result['net_buy_days_pct'] = float(net_days / total_days * 100) if total_days else None

        # Classification
        net_total = result['net_buy_value_20d']
        days_pct = result['net_buy_days_pct'] or 0
        if net_total > 0 and days_pct >= 65:
            result['foreign_pressure'] = 'strong_buy'
            result['canslim_i'] = True
        elif net_total > 0 and days_pct >= 50:
            result['foreign_pressure'] = 'buy'
            result['canslim_i'] = True
        elif net_total < 0 and days_pct <= 35:
            result['foreign_pressure'] = 'strong_sell'
        elif net_total < 0:
            result['foreign_pressure'] = 'sell'
        else:
            result['foreign_pressure'] = 'neutral'

    except Exception:
        pass

    return result


# ──────────────────────────────────────────────────────────────────────
# COMPOSITE FUNDAMENTAL SCORE
# ──────────────────────────────────────────────────────────────────────

def get_fundamental_score(symbol: str, fast: bool = False) -> Dict:
    """
    Tổng hợp C + A + I.
    fast=True: chỉ tính C + I (skip A để nhanh hơn).

    Returns dict với:
      - canslim_c, canslim_a, canslim_i: bool
      - canslim_score: 0-100 (composite)
      - eps_yoy_pct, eps_3y_cagr_pct, foreign_net_20d
    """
    out = {
        'symbol': symbol,
        'canslim_c': False,
        'canslim_a': False,
        'canslim_i': False,
        'canslim_score': 0,
        'eps_yoy_pct': None,
        'eps_3y_cagr_pct': None,
        'foreign_net_20d': None,
        'foreign_pressure': 'unknown',
    }

    c = calc_eps_growth_yoy(symbol)
    out['canslim_c'] = c['canslim_c']
    out['eps_yoy_pct'] = c['eps_yoy_pct']

    if not fast:
        a = calc_annual_growth(symbol)
        out['canslim_a'] = a['canslim_a']
        out['eps_3y_cagr_pct'] = a['eps_3y_cagr_pct']

    i = calc_foreign_flow(symbol)
    out['canslim_i'] = i['canslim_i']
    out['foreign_net_20d'] = i['net_buy_value_20d']
    out['foreign_pressure'] = i['foreign_pressure']

    # Composite score 0-100
    score = 0
    # C: 35 điểm
    if out['canslim_c']:
        score += 35
    elif c['eps_yoy_pct'] is not None and c['eps_yoy_pct'] > 10:
        score += 20
    elif c['eps_yoy_pct'] is not None and c['eps_yoy_pct'] > 0:
        score += 10
    # A: 25 điểm
    if out['canslim_a']:
        score += 25
    elif out['eps_3y_cagr_pct'] is not None and out['eps_3y_cagr_pct'] > 10:
        score += 12
    # I: 40 điểm (foreign flow rất quan trọng ở VN)
    if i['foreign_pressure'] == 'strong_buy':
        score += 40
    elif i['foreign_pressure'] == 'buy':
        score += 25
    elif i['foreign_pressure'] == 'neutral':
        score += 10
    elif i['foreign_pressure'] == 'sell':
        score -= 10
    elif i['foreign_pressure'] == 'strong_sell':
        score -= 20

    out['canslim_score'] = max(0, min(100, score))
    return out
