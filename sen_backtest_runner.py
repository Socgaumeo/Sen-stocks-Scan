#!/usr/bin/env python3
"""
sen_backtest_runner.py — Chạy backtest trên data thật từ vnstock.

Workflow:
  1. Fetch OHLCV cho universe stocks (cache parquet)
  2. Fetch VNI history
  3. Run backtest với multiple configs để compare
  4. Output: report.json + trade_log.csv + equity_curve.csv

Usage:
  python sen_backtest_runner.py                   # default 18 tháng, 30 stocks
  python sen_backtest_runner.py --months 24       # 2 năm
  python sen_backtest_runner.py --universe vn30   # chỉ VN30
  python sen_backtest_runner.py --compare         # compare 4 configs
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import pandas as pd
import numpy as np

# Local
from sen_backtest import run_backtest, print_backtest_report, BacktestResult


# ══════════════════════════════════════════════════════════════════════
# CONFIG
# ══════════════════════════════════════════════════════════════════════

WORKSPACE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(WORKSPACE, 'cache_backtest')
RESULT_DIR = os.path.join(WORKSPACE, 'backtest_results')

# Universes
VN30_STOCKS = [
    'ACB', 'BCM', 'BID', 'BVH', 'CTG', 'FPT', 'GAS', 'GVR', 'HDB', 'HPG',
    'MBB', 'MSN', 'MWG', 'PLX', 'POW', 'SAB', 'SHB', 'SSB', 'SSI', 'STB',
    'TCB', 'TPB', 'VCB', 'VHM', 'VIB', 'VIC', 'VJC', 'VNM', 'VPB', 'VRE',
]

# Top 50 liquid HOSE - mở rộng từ VN30 + một số mid-cap thanh khoản tốt
TOP_LIQUID_50 = VN30_STOCKS + [
    'NVL', 'KDH', 'DXG', 'PDR', 'NLG', 'DIG', 'KBC', 'HDC',  # real estate
    'VND', 'HCM', 'VCI', 'SHS', 'VIX', 'FTS',                # brokers
    'NKG', 'HSG', 'DGC', 'DCM', 'DPM',                        # materials
    'DGW', 'PNJ', 'FRT',                                      # retail
]


# ══════════════════════════════════════════════════════════════════════
# DATA FETCHING WITH CACHE
# ══════════════════════════════════════════════════════════════════════

def fetch_or_cache(symbol: str, start: str, end: str, source: str = 'KBS',
                   force_refresh: bool = False) -> Optional[pd.DataFrame]:
    """Fetch OHLCV với cache parquet. Return DataFrame chuẩn hóa giá VND nguyên."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f'{symbol}_{source}.parquet')

    # Try cache
    if not force_refresh and os.path.exists(cache_path):
        try:
            df = pd.read_parquet(cache_path)
            if not df.empty:
                df_max = pd.to_datetime(df['time']).max()
                target = pd.to_datetime(end)
                if (target - df_max).days <= 3:
                    # Use cache, filter by date range
                    mask = (df['time'] >= start) & (df['time'] <= end)
                    return df[mask].sort_values('time').reset_index(drop=True)
        except Exception:
            pass

    # Fetch from vnstock
    try:
        from vnstock import Vnstock
        stock = Vnstock().stock(symbol=symbol, source=source)
        df = stock.quote.history(start=start, end=end, interval='1D')
        if df is None or df.empty:
            return None
        df = df.sort_values('time').reset_index(drop=True)
        df['time'] = pd.to_datetime(df['time']).dt.strftime('%Y-%m-%d')

        # Normalize price (KBS trả nghìn đồng cho stock)
        if source == 'KBS' and symbol != 'VNINDEX' and df['close'].median() < 1000:
            for col in ['open', 'high', 'low', 'close']:
                if col in df.columns:
                    df[col] = df[col] * 1000

        # Cache
        df.to_parquet(cache_path, index=False)
        return df
    except Exception as e:
        print(f"  ⚠️ {symbol}: {e}")
        return None


def fetch_universe(symbols: List[str], start: str, end: str,
                   force_refresh: bool = False) -> Dict[str, pd.DataFrame]:
    """Fetch all universe stocks, return dict."""
    print(f"\n[1/3] Fetching {len(symbols)} stocks ({start} → {end})...")
    data = {}
    success = 0
    for i, sym in enumerate(symbols, 1):
        df = fetch_or_cache(sym, start, end, source='KBS', force_refresh=force_refresh)
        if df is not None and len(df) >= 200:  # cần ≥ 200 phiên cho MA200
            data[sym] = df
            success += 1
        if i % 10 == 0:
            print(f"  Progress: {i}/{len(symbols)} ({success} OK)")
        time.sleep(0.15)
    print(f"  ✓ Fetched {success}/{len(symbols)} stocks")
    return data


def fetch_vnindex(start: str, end: str, force_refresh: bool = False) -> Optional[pd.DataFrame]:
    print(f"\n[2/3] Fetching VNINDEX...")
    # VCI for VNINDEX (returns điểm format, no scaling)
    df = fetch_or_cache('VNINDEX', start, end, source='VCI', force_refresh=force_refresh)
    if df is not None:
        print(f"  ✓ VNI: {len(df)} bars, {df['close'].iloc[0]:.0f} → {df['close'].iloc[-1]:.0f}")
    return df


# ══════════════════════════════════════════════════════════════════════
# RUN MULTIPLE CONFIGS
# ══════════════════════════════════════════════════════════════════════

CONFIGS = {
    'baseline': {
        'rebalance_days': 5, 'max_positions': 5, 'risk_per_trade_pct': 2.0,
        'stop_loss_atr_mult': 2.0, 'target_r_multiple': 3.0,
        'rs_threshold': 70, 'score_threshold': 60,
        'use_market_filter': True,
    },
    'aggressive': {
        # Lower thresholds, more trades
        'rebalance_days': 5, 'max_positions': 8, 'risk_per_trade_pct': 2.5,
        'stop_loss_atr_mult': 2.5, 'target_r_multiple': 2.5,
        'rs_threshold': 60, 'score_threshold': 55,
        'use_market_filter': True,
    },
    'conservative': {
        # Higher thresholds, fewer but better trades
        'rebalance_days': 5, 'max_positions': 4, 'risk_per_trade_pct': 1.5,
        'stop_loss_atr_mult': 1.5, 'target_r_multiple': 4.0,
        'rs_threshold': 80, 'score_threshold': 70,
        'use_market_filter': True,
    },
    'no_market_filter': {
        # Same as baseline but ignore market regime → để show value của filter
        'rebalance_days': 5, 'max_positions': 5, 'risk_per_trade_pct': 2.0,
        'stop_loss_atr_mult': 2.0, 'target_r_multiple': 3.0,
        'rs_threshold': 70, 'score_threshold': 60,
        'use_market_filter': False,
    },
}


def run_single_config(name: str, config: Dict,
                      stock_data: Dict, vni_df: pd.DataFrame,
                      capital: float) -> Dict:
    print(f"\n  Running config: {name}")
    t0 = time.time()
    result = run_backtest(
        stock_data=stock_data,
        vni_df=vni_df,
        initial_capital=capital,
        **config,
    )
    duration = time.time() - t0
    print(f"  ✓ {name}: return={result.total_return_pct:+.1f}% "
          f"vs VNI {result.vni_return_pct:+.1f}%, "
          f"alpha={result.alpha_pct:+.1f}%, "
          f"trades={result.num_trades}, "
          f"win={result.win_rate_pct:.0f}%, "
          f"DD={result.max_drawdown_pct:.1f}%, "
          f"sharpe={result.sharpe:.2f} "
          f"({duration:.1f}s)")
    return {
        'name': name,
        'config': config,
        'result': result,
    }


# ══════════════════════════════════════════════════════════════════════
# REPORTING
# ══════════════════════════════════════════════════════════════════════

def save_results(runs: List[Dict], output_dir: str):
    os.makedirs(output_dir, exist_ok=True)

    # JSON summary
    summary = {
        'run_at': datetime.now().isoformat(),
        'configs': []
    }
    for run in runs:
        r = run['result']
        summary['configs'].append({
            'name': run['name'],
            'config': run['config'],
            'metrics': {
                'initial_capital': r.initial_capital,
                'final_capital': r.final_capital,
                'total_return_pct': round(r.total_return_pct, 2),
                'vni_return_pct': round(r.vni_return_pct, 2),
                'alpha_pct': round(r.alpha_pct, 2),
                'num_trades': r.num_trades,
                'win_rate_pct': round(r.win_rate_pct, 1),
                'avg_win_pct': round(r.avg_win_pct, 2),
                'avg_loss_pct': round(r.avg_loss_pct, 2),
                'profit_factor': round(r.profit_factor, 2),
                'max_drawdown_pct': round(r.max_drawdown_pct, 2),
                'sharpe': round(r.sharpe, 2),
            },
            'exit_reasons': _count_exit_reasons(r.closed_positions),
        })

    json_path = os.path.join(output_dir, 'summary.json')
    with open(json_path, 'w') as f:
        json.dump(summary, f, indent=2, default=str)
    print(f"\n  📄 Summary: {json_path}")

    # Trade logs (1 CSV per config)
    for run in runs:
        r = run['result']
        if not r.closed_positions:
            continue
        trades = pd.DataFrame([{
            'symbol': p.symbol,
            'entry_date': p.entry_date,
            'exit_date': p.exit_date,
            'entry_price': p.entry_price,
            'exit_price': p.exit_price,
            'shares': p.shares,
            'invested': p.invested,
            'pnl': p.pnl,
            'pnl_pct': p.pnl_pct,
            'exit_reason': p.exit_reason,
            'hold_days': (pd.to_datetime(p.exit_date) - pd.to_datetime(p.entry_date)).days
                         if p.exit_date else None,
        } for p in r.closed_positions])
        csv_path = os.path.join(output_dir, f'trades_{run["name"]}.csv')
        trades.to_csv(csv_path, index=False)

    # Equity curves combined
    eq_data = []
    for run in runs:
        for e in run['result'].equity_curve:
            eq_data.append({'config': run['name'], **e})
    if eq_data:
        eq_df = pd.DataFrame(eq_data)
        eq_path = os.path.join(output_dir, 'equity_curves.csv')
        eq_df.to_csv(eq_path, index=False)


def _count_exit_reasons(positions) -> Dict[str, int]:
    counts = {}
    for p in positions:
        r = p.exit_reason or 'unknown'
        counts[r] = counts.get(r, 0) + 1
    return counts


def print_comparison_table(runs: List[Dict]):
    print(f"\n╔{'═' * 100}╗")
    print(f"║ {'COMPARISON':^98} ║")
    print(f"╠{'═' * 100}╣")
    print(f"║ {'Config':<20} {'Return':>10} {'VNI':>8} {'Alpha':>8} {'Trades':>8} {'Win%':>8} {'PF':>6} {'DD%':>8} {'Sharpe':>8} ║")
    print(f"╠{'─' * 100}╣")
    for run in runs:
        r = run['result']
        print(f"║ {run['name']:<20} "
              f"{r.total_return_pct:>+9.1f}% "
              f"{r.vni_return_pct:>+7.1f}% "
              f"{r.alpha_pct:>+7.1f}% "
              f"{r.num_trades:>8} "
              f"{r.win_rate_pct:>7.0f}% "
              f"{r.profit_factor:>6.2f} "
              f"{r.max_drawdown_pct:>+7.1f}% "
              f"{r.sharpe:>8.2f} ║")
    print(f"╚{'═' * 100}╝")


# ══════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--months', type=int, default=18,
                       help='Số tháng lookback (default 18)')
    parser.add_argument('--start', type=str, default=None,
                       help='Test start date YYYY-MM-DD (overrides --months)')
    parser.add_argument('--end', type=str, default=None,
                       help='Test end date YYYY-MM-DD (default today)')
    parser.add_argument('--cache-suffix', type=str, default='',
                       help='Suffix cho cache_backtest dir (vd "bear" → cache_backtest_bear)')
    parser.add_argument('--universe', choices=['vn30', 'top50'], default='vn30',
                       help='Universe stocks (default vn30)')
    parser.add_argument('--capital', type=float, default=200_000_000,
                       help='Initial capital VND (default 200tr)')
    parser.add_argument('--config', default='baseline',
                       choices=['baseline', 'aggressive', 'conservative', 'no_market_filter'],
                       help='Single config (ignored if --compare)')
    parser.add_argument('--compare', action='store_true',
                       help='Run all 4 configs to compare')
    parser.add_argument('--force-refresh', action='store_true',
                       help='Bỏ cache, fetch lại từ vnstock')
    args = parser.parse_args()

    # Date range — explicit --start/--end override --months
    global CACHE_DIR
    if args.cache_suffix:
        CACHE_DIR = os.path.join(WORKSPACE, f'cache_backtest_{args.cache_suffix}')

    if args.start is not None:
        # Need ~280 calendar days of warmup before test_start so MA200 ready
        test_start = pd.to_datetime(args.start)
        end = (pd.to_datetime(args.end) if args.end else datetime.now()).strftime('%Y-%m-%d')
        start = (test_start - pd.Timedelta(days=300)).strftime('%Y-%m-%d')
    else:
        end = datetime.now().strftime('%Y-%m-%d')
        start = (datetime.now() - timedelta(days=args.months * 31 + 60)).strftime('%Y-%m-%d')
    # extra days reserved for MA200 buffer

    # Universe
    universe = VN30_STOCKS if args.universe == 'vn30' else TOP_LIQUID_50
    print(f"""
╔══════════════════════════════════════════════════════╗
║       🪷 SEN BACKTEST — Real Data                    ║
╠══════════════════════════════════════════════════════╣
║ Period:    {start} → {end}                ║
║ Universe:  {args.universe.upper()} ({len(universe)} stocks)
║ Capital:   {args.capital:,.0f} VND                       
║ Mode:      {'COMPARE 4 configs' if args.compare else f'Single ({args.config})'}
╚══════════════════════════════════════════════════════╝
""")

    # 1. Fetch data
    stock_data = fetch_universe(universe, start, end, force_refresh=args.force_refresh)
    if len(stock_data) < 10:
        print(f"❌ Quá ít data ({len(stock_data)} stocks), abort")
        return

    # 2. Fetch VNI
    vni_df = fetch_vnindex(start, end, force_refresh=args.force_refresh)
    if vni_df is None or len(vni_df) < 200:
        print("❌ Không đủ VNI data, abort")
        return

    # Trim vni_df sao cho vni_df[200] == test_start (engine starts at i=200)
    if args.start is not None:
        ts = vni_df.index[vni_df['time'] >= args.start]
        if len(ts) == 0:
            print(f"❌ Không có VNI data sau {args.start}")
            return
        test_start_idx = ts.min()
        trim = int(test_start_idx) - 200
        if trim > 0:
            print(f"  Trim {trim} bars để engine bắt đầu trade từ {args.start} (i=200 = vni_df[{test_start_idx}])")
            vni_df = vni_df.iloc[trim:].reset_index(drop=True)
            print(f"  After trim: vni_df[200] = {vni_df.iloc[200]['time']}, len={len(vni_df)}")
        elif trim < 0:
            print(f"  ⚠️ Warmup không đủ: cần thêm {-trim} bars trước {args.start}")

    # 3. Run backtests
    print(f"\n[3/3] Running backtest(s)...")
    if args.compare:
        runs = []
        for name, cfg in CONFIGS.items():
            run = run_single_config(name, cfg, stock_data, vni_df, args.capital)
            runs.append(run)
        print_comparison_table(runs)
    else:
        cfg = CONFIGS[args.config]
        run = run_single_config(args.config, cfg, stock_data, vni_df, args.capital)
        runs = [run]
        print_backtest_report(run['result'])

    # 4. Save
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_dir = os.path.join(RESULT_DIR, f'run_{timestamp}')
    save_results(runs, out_dir)
    print(f"\n✅ Done. Results in: {out_dir}")


if __name__ == '__main__':
    main()
