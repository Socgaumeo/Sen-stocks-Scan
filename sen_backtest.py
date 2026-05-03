"""
sen_backtest.py — Backtest CANSLIM scoring strategy trên lịch sử.

Mục tiêu: trả lời câu hỏi "nếu 1 năm qua tao mua top picks weekly, return là gì?"
Output: win rate, total return, max drawdown, Sharpe ratio, vs buy-hold VNI.
"""

from typing import Dict, List, Optional
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import pandas as pd
import numpy as np

from sen_indicators import (
    calc_rsi, calc_macd, calc_ma, calc_atr,
    calc_rs_rating, calc_smart_volume_surge, calc_distance_from_high,
    calc_market_score, MARKET_BUY_MODE,
)


@dataclass
class Position:
    symbol: str
    entry_date: str
    entry_price: float
    shares: int
    stop_loss: float
    target: float
    invested: float
    exit_date: Optional[str] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None
    pnl: Optional[float] = None
    pnl_pct: Optional[float] = None


@dataclass
class BacktestResult:
    initial_capital: float
    final_capital: float
    total_return_pct: float
    vni_return_pct: float
    alpha_pct: float
    num_trades: int
    win_rate_pct: float
    avg_win_pct: float
    avg_loss_pct: float
    profit_factor: float
    max_drawdown_pct: float
    sharpe: float
    closed_positions: List[Position] = field(default_factory=list)
    equity_curve: List[Dict] = field(default_factory=list)


def screen_stock_at_date(df: pd.DataFrame, vni_returns: pd.Series,
                         as_of_date: str) -> Optional[Dict]:
    """
    Chấm điểm 1 stock tại 1 thời điểm trong lịch sử (using only data up to that point).
    Tránh look-ahead bias.

    df: stock OHLCV với cột 'time' dạng string YYYY-MM-DD
    vni_returns: pd.Series of VNI daily returns (index = position in vni_df)
    as_of_date: 'YYYY-MM-DD' — chỉ dùng data <= ngày này
    """
    # Filter df: chỉ lấy bars <= as_of_date
    df_view = df[df['time'] <= as_of_date].reset_index(drop=True)
    if len(df_view) < 60:
        return None

    close = df_view['close']
    vol = df_view['volume']

    stock_returns = close.pct_change().dropna()

    min_len = min(len(stock_returns), len(vni_returns))
    if min_len < 30:
        return None

    rs = calc_rs_rating(
        stock_returns.iloc[-min_len:].reset_index(drop=True),
        vni_returns.iloc[-min_len:].reset_index(drop=True),
    )

    ma20 = calc_ma(close, 20)
    ma50 = calc_ma(close, 50) if len(close) >= 50 else None
    cur = float(close.iloc[-1])

    above_ma20 = ma20 is not None and cur > ma20
    above_ma50 = ma50 is not None and cur > ma50

    surge, vol_class = calc_smart_volume_surge(df_view)
    dist_high = calc_distance_from_high(close)
    atr = calc_atr(df_view)

    # Score
    score = 0
    score += min(rs, 100) * 0.5
    if vol_class == 'accumulation':
        score += min(surge * 10, 30) * 0.3
    elif vol_class == 'distribution':
        score -= 15  # penalty
    score += (100 - dist_high) * 0.2
    if above_ma20 and above_ma50:
        score += 5

    return {
        'price': cur,
        'rs': rs,
        'above_ma20': above_ma20,
        'above_ma50': above_ma50,
        'vol_surge': surge,
        'vol_class': vol_class,
        'dist_high': dist_high,
        'atr': atr,
        'score': score,
    }


def calc_market_at_date(vni_df: pd.DataFrame, as_of_idx: int) -> Dict:
    """Market score tại 1 ngày trong lịch sử."""
    if as_of_idx < 200:
        return {'score': 50, 'signal': 'NEUTRAL', 'mode': 'HOLD'}

    df_view = vni_df.iloc[:as_of_idx + 1]
    close = df_view['close']
    rsi = calc_rsi(close, 14)
    macd = calc_macd(close)
    price = float(close.iloc[-1])
    ma20 = calc_ma(close, 20)
    ma50 = calc_ma(close, 50)
    ma200 = calc_ma(close, 200)

    # Skip breadth in backtest (quá expensive)
    score, signal = calc_market_score(rsi, macd, price, ma20, ma50, ma200, breadth_pct=None)
    return {'score': score, 'signal': signal, 'mode': MARKET_BUY_MODE.get(signal, 'HOLD')}


def run_backtest(
    stock_data: Dict[str, pd.DataFrame],   # {symbol: df with time, close, volume, high, low}
    vni_df: pd.DataFrame,
    initial_capital: float = 100_000_000,  # 100tr
    rebalance_days: int = 5,               # rebalance hàng tuần
    max_positions: int = 5,
    risk_per_trade_pct: float = 2.0,       # 2% rủi ro / trade
    stop_loss_atr_mult: float = 2.0,       # SL = entry - 2×ATR
    target_r_multiple: float = 3.0,        # target = entry + 3R
    rs_threshold: float = 70,
    score_threshold: float = 60,
    use_market_filter: bool = True,
) -> BacktestResult:
    """
    Backtest đơn giản:
    - Mỗi `rebalance_days`, score tất cả stocks tại thời điểm đó
    - Chọn top picks vượt threshold (theo market mode)
    - Mua với position size = (risk_per_trade × capital) / (entry - stop_loss)
    - Close khi: hit stop loss / hit target / RS drop dưới 50
    """
    # Align dates
    vni_df = vni_df.sort_values('time').reset_index(drop=True)
    vni_df['time'] = vni_df['time'].astype(str)
    vni_close = vni_df['close']
    vni_returns_full = vni_close.pct_change().fillna(0)
    # Map từ date string → cumulative return series cho RS calc
    # vni_returns_dated: Series với index = date string
    vni_returns_dated = pd.Series(vni_returns_full.values, index=vni_df['time'].values)

    # Build date index
    dates = vni_df['time'].tolist()
    n = len(dates)

    # Pre-process stock data: ensure 'time' is string
    aligned_stocks = {}
    for sym, df in stock_data.items():
        if df is None or df.empty:
            continue
        df = df.sort_values('time').reset_index(drop=True)
        df['time'] = df['time'].astype(str)
        aligned_stocks[sym] = df

    cash = initial_capital
    open_positions: Dict[str, Position] = {}
    closed_positions: List[Position] = []
    equity_curve = []

    for i in range(200, n):  # bắt đầu sau khi MA200 có data
        today = dates[i]

        # ── 1. Mark-to-market & check exits ────────────────────────────
        positions_to_close = []
        for sym, pos in open_positions.items():
            df = aligned_stocks.get(sym)
            if df is None:
                continue
            row = df[df['time'] == today]
            if row.empty:
                continue
            today_low = float(row['low'].iloc[0])
            today_high = float(row['high'].iloc[0])
            today_close = float(row['close'].iloc[0])

            exit_price = None
            exit_reason = None

            # Stop loss hit (intraday low ≤ SL)
            if today_low <= pos.stop_loss:
                exit_price = pos.stop_loss
                exit_reason = 'stop_loss'
            # Target hit
            elif today_high >= pos.target:
                exit_price = pos.target
                exit_reason = 'target'

            if exit_price is None:
                # Check RS deterioration (only every 5 days to save compute)
                if i % 5 == 0:
                    vni_rs = vni_returns_dated.loc[:today]
                    screen = screen_stock_at_date(df, vni_rs, today)
                    if screen and screen['rs'] < 40:
                        exit_price = today_close
                        exit_reason = 'rs_drop'

            if exit_price is not None:
                pos.exit_date = today
                pos.exit_price = exit_price
                pos.exit_reason = exit_reason
                pos.pnl = (exit_price - pos.entry_price) * pos.shares
                pos.pnl_pct = (exit_price - pos.entry_price) / pos.entry_price * 100
                cash += exit_price * pos.shares
                closed_positions.append(pos)
                positions_to_close.append(sym)

        for sym in positions_to_close:
            del open_positions[sym]

        # ── 2. Compute current equity ──────────────────────────────────
        positions_value = 0
        for sym, pos in open_positions.items():
            df = aligned_stocks.get(sym)
            if df is None:
                # Worst case: dùng entry price
                positions_value += pos.entry_price * pos.shares
                continue
            row = df[df['time'] == today]
            if not row.empty:
                positions_value += float(row['close'].iloc[0]) * pos.shares
            else:
                # Date không có (holiday/missing) — dùng last close <= today
                prior = df[df['time'] <= today]
                if not prior.empty:
                    positions_value += float(prior['close'].iloc[-1]) * pos.shares
                else:
                    # Chưa có data tới ngày này — dùng entry
                    positions_value += pos.entry_price * pos.shares
        equity = cash + positions_value
        equity_curve.append({
            'date': today,
            'equity': equity,
            'cash': cash,
            'positions_value': positions_value,
            'num_positions': len(open_positions),
        })

        # ── 3. Rebalance check ────────────────────────────────────────
        if i % rebalance_days != 0:
            continue

        # Market regime
        market = calc_market_at_date(vni_df, i)
        if use_market_filter and market['mode'] in ('TRIM', 'CASH'):
            continue  # không mua mới khi thị trường xấu

        # Adjust thresholds theo mode
        if market['mode'] == 'SELECTIVE':
            rs_min = max(rs_threshold, 75)
            score_min = max(score_threshold, 65)
        elif market['mode'] == 'HOLD':
            continue  # chỉ giữ
        else:
            rs_min = rs_threshold
            score_min = score_threshold

        # Score all stocks
        candidates = []
        vni_rs = vni_returns_dated.loc[:today]
        for sym, df in aligned_stocks.items():
            if sym in open_positions:
                continue
            sym_rows = df[df['time'] == today]
            if sym_rows.empty:
                continue
            screen = screen_stock_at_date(df, vni_rs, today)
            if screen is None:
                continue
            if (screen['rs'] >= rs_min and
                screen['score'] >= score_min and
                screen['above_ma20'] and
                screen['vol_class'] in ('accumulation', 'neutral') and
                screen['atr'] is not None):
                candidates.append({'symbol': sym, **screen})

        candidates.sort(key=lambda x: x['score'], reverse=True)

        # Mua top picks (đến tối đa max_positions)
        slots_available = max_positions - len(open_positions)
        if slots_available <= 0:
            continue

        for cand in candidates[:slots_available]:
            entry = cand['price']
            atr = cand['atr']
            stop = entry - stop_loss_atr_mult * atr
            risk_per_share = entry - stop
            if risk_per_share <= 0:
                continue
            target = entry + target_r_multiple * risk_per_share

            # Position size by risk
            risk_amount = equity * (risk_per_trade_pct / 100)
            shares = int(risk_amount / risk_per_share)
            cost = shares * entry
            if shares <= 0 or cost > cash * 0.95:
                # nếu không đủ tiền, skip hoặc cap by cash
                shares = int(cash * 0.20 / entry)  # max 20% cash / pick
                cost = shares * entry
                if shares <= 0:
                    continue

            cash -= cost
            open_positions[cand['symbol']] = Position(
                symbol=cand['symbol'],
                entry_date=today,
                entry_price=entry,
                shares=shares,
                stop_loss=stop,
                target=target,
                invested=cost,
            )

    # ── Close all remaining positions at last date ───────────────────
    last_date = dates[-1]
    for sym, pos in list(open_positions.items()):
        df = aligned_stocks.get(sym)
        if df is None:
            continue
        row = df[df['time'] == last_date]
        if row.empty:
            row = df.tail(1)
        exit_price = float(row['close'].iloc[0])
        pos.exit_date = last_date
        pos.exit_price = exit_price
        pos.exit_reason = 'end_of_test'
        pos.pnl = (exit_price - pos.entry_price) * pos.shares
        pos.pnl_pct = (exit_price - pos.entry_price) / pos.entry_price * 100
        cash += exit_price * pos.shares
        closed_positions.append(pos)

    final_capital = cash
    total_return_pct = (final_capital - initial_capital) / initial_capital * 100

    # VNI buy-hold return (start at i=200, end at last date)
    vni_start = float(vni_close.iloc[200])
    vni_end = float(vni_close.iloc[-1])
    vni_return = (vni_end - vni_start) / vni_start * 100

    # Stats
    wins = [p for p in closed_positions if p.pnl_pct and p.pnl_pct > 0]
    losses = [p for p in closed_positions if p.pnl_pct and p.pnl_pct <= 0]
    win_rate = len(wins) / len(closed_positions) * 100 if closed_positions else 0
    avg_win = np.mean([p.pnl_pct for p in wins]) if wins else 0
    avg_loss = np.mean([p.pnl_pct for p in losses]) if losses else 0
    total_win = sum(p.pnl for p in wins) if wins else 0
    total_loss = abs(sum(p.pnl for p in losses)) if losses else 1
    profit_factor = total_win / total_loss if total_loss else float('inf')

    # Drawdown
    eq_series = pd.Series([e['equity'] for e in equity_curve])
    running_max = eq_series.cummax()
    drawdown = (eq_series - running_max) / running_max * 100
    max_dd = float(drawdown.min()) if len(drawdown) else 0

    # Sharpe (simple, daily)
    eq_returns = eq_series.pct_change().dropna()
    sharpe = (eq_returns.mean() / eq_returns.std() * np.sqrt(252)) if eq_returns.std() > 0 else 0

    return BacktestResult(
        initial_capital=initial_capital,
        final_capital=final_capital,
        total_return_pct=total_return_pct,
        vni_return_pct=vni_return,
        alpha_pct=total_return_pct - vni_return,
        num_trades=len(closed_positions),
        win_rate_pct=win_rate,
        avg_win_pct=float(avg_win),
        avg_loss_pct=float(avg_loss),
        profit_factor=float(profit_factor),
        max_drawdown_pct=max_dd,
        sharpe=float(sharpe),
        closed_positions=closed_positions,
        equity_curve=equity_curve,
    )


def print_backtest_report(r: BacktestResult):
    print(f"""
╔══════════════════════════════════════════════════════╗
║            BACKTEST RESULT                           ║
╠══════════════════════════════════════════════════════╣
║ Initial:        {r.initial_capital:>20,.0f} VND    ║
║ Final:          {r.final_capital:>20,.0f} VND    ║
║ Total Return:   {r.total_return_pct:>20.2f} %      ║
║ VNI Buy-Hold:   {r.vni_return_pct:>20.2f} %      ║
║ Alpha:          {r.alpha_pct:>20.2f} %      ║
╠══════════════════════════════════════════════════════╣
║ Trades:         {r.num_trades:>20}        ║
║ Win Rate:       {r.win_rate_pct:>20.1f} %      ║
║ Avg Win:        {r.avg_win_pct:>20.2f} %      ║
║ Avg Loss:       {r.avg_loss_pct:>20.2f} %      ║
║ Profit Factor:  {r.profit_factor:>20.2f}        ║
║ Max DD:         {r.max_drawdown_pct:>20.2f} %      ║
║ Sharpe:         {r.sharpe:>20.2f}        ║
╚══════════════════════════════════════════════════════╝
""")
