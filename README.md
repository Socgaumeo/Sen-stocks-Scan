# SEN SCAN V2 — VN Stock Market Scanner (CANSLIM Full)

Phiên bản nâng cấp từ `sen_scan.py`. Fix bug nguy hiểm + thêm CANSLIM full + position sizing + backtest verification.

## File structure

```
sen_v2/
├── sen_indicators.py        # Technical indicators
├── sen_fundamentals.py      # CANSLIM C, A, I (EPS, foreign flow)
├── sen_backtest.py          # Backtest engine
├── sen_backtest_runner.py   # Backtest CLI runner (real data + cache)
├── make_demo_data.py        # Synthetic data generator (offline test)
└── sen_scan_v2.py           # Main daily scanner
```

## Quick start

### 1. Chạy daily scan (sản phẩm chính, dùng hàng ngày)
```bash
python sen_scan_v2.py                       # full scan ~3-5 phút
python sen_scan_v2.py --no-fundamentals     # fast ~1 phút
python sen_scan_v2.py --top-n 30            # ít stocks hơn để test
```

### 2. Chạy backtest để verify scoring
```bash
# Test offline trước với synthetic data:
python make_demo_data.py
python sen_backtest_runner.py --compare

# Sau đó chạy real data:
python sen_backtest_runner.py --compare --universe vn30 --months 18
```

## ⚠️ Insights quan trọng từ backtest

Tao đã chạy backtest trên synthetic data có 30 mã (mix winners/losers/sideway). Kết quả:

| Universe | Config | Return | VNI | Alpha | Win% | DD% | Sharpe |
|----------|--------|--------|-----|-------|------|-----|--------|
| 30 mixed stocks | baseline | -6.8% | +9.4% | -16% | 32% | -21% | -0.35 |
| 30 mixed stocks | conservative (rs≥80) | -0.1% | +9.4% | -10% | 32% | -22% | 0.07 |
| 30 mixed stocks | no_market_filter | -17.6% | +9.4% | -27% | 19% | -28% | -1.12 |
| **13 trending+breakout only** | **baseline** | **+36.6%** | **+10.5%** | **+26%** | **50%** | **-5.5%** | **2.43** |

**Bài học:**
1. **Universe quality > scoring algorithm**. Nếu m feed garbage stocks vào, scoring không cứu được.
2. **Market regime filter là essential** — bỏ filter là alpha tệ nhất (-27%).
3. **Pre-filter universe** trước scoring (đã thêm vào `screen_stocks`): loại stocks có MA50 < MA200 × 0.97 và 6M return < -10%.
4. **Conservative threshold** (rs≥80) tốt hơn aggressive — entry chuẩn hơn dù trade ít hơn.

→ Trên data thật của VN market, kỳ vọng kết quả nằm giữa 2 thái cực này. M cần backtest trên data thật để xác định.

## Thay đổi vs v1

### 🔴 Bug fixes
- `PriceUnit` chuẩn hóa đơn vị giá → fix stop loss & PnL sai
- RS exit dùng `< 40` thay vì `< 0` (không bao giờ chạy ở v1)
- Top picks không bịa khi market xấu — trả `NO_BUY` mode

### 🟡 Enhancements
- **Smart volume surge**: phân biệt accumulation vs distribution
- **Position sizing**: 2% risk/trade, cap 20% per pick
- **ATR-based stop loss**: `max(MA20-0.5×ATR, entry-2×ATR, entry×0.92)`
- **Anti-correlation**: max 2 picks/sector
- **OHLCV cache** parquet
- **Pre-filter universe** loại downtrend stocks trước scoring

### 🟢 New
- **CANSLIM C** (EPS YoY ≥25%), **A** (3y CAGR ≥25%), **I** (foreign net buy 20D)
- **Market regime gating** 5-mode (FULL/SELECTIVE/HOLD/TRIM/CASH)
- **Action plan per pick**: entry zone, SL, target 1, target 2, suggested shares, risk %
- **Backtest module** với multi-config comparison

## Configs khả dụng trong backtest

```python
'baseline':         rs≥70, score≥60, max 5 pos, 2% risk/trade, 1:3 R:R
'aggressive':       rs≥60, score≥55, max 8 pos, 2.5% risk, 1:2.5 R:R
'conservative':     rs≥80, score≥70, max 4 pos, 1.5% risk, 1:4 R:R
'no_market_filter': baseline nhưng ignore market regime (để show value của filter)
```

## Format Portfolio JSON

`memory/sen_portfolio.json` cần lưu giá ở **VND nguyên**:

```json
{
  "initial_capital": 200000000,
  "cash": 50000000,
  "positions": [
    {
      "symbol": "HPG",
      "entry_price": 25000,
      "current_price": 27500,
      "shares": 1000,
      "stop_loss": 23000,
      "entry_date": "2026-04-15"
    }
  ]
}
```

## Output JSON

```json
{
  "scan_date": "2026-05-03",
  "version": "2.0",
  "market": {
    "vni_price": 1320.5,
    "market_score": 65,
    "market_signal": "LEANING_BULL",
    "market_mode": "SELECTIVE",
    "rsi_14": 58.3,
    "breadth_pct": 52.0
  },
  "top_picks_plan": {
    "mode": "SELECTIVE",
    "action": "BUY",
    "reason": "Market LEANING_BULL → mode SELECTIVE (rs≥75, score≥70)",
    "picks": [
      {
        "symbol": "FPT",
        "rs_rating": 82,
        "tech_score": 80,
        "fund_score": 70,
        "total_score": 76,
        "canslim_c": true, "canslim_a": true, "canslim_i": true,
        "vol_class": "accumulation",
        "action": "BUY",
        "entry_zone_low": 128000,
        "entry_zone_high": 130000,
        "stop_loss": 125500,
        "stop_loss_pct": -3.5,
        "target_1": 138000,
        "target_2": 143500,
        "suggested_shares": 300,
        "suggested_invest_vnd": 39000000,
        "risk_amount_vnd": 1350000,
        "risk_pct_of_capital": 0.68,
        "size_limited_by": "cap_20pct"
      }
    ]
  },
  "portfolio_check": {
    "positions": [
      {
        "symbol": "HPG",
        "pnl_pct": 12.5,
        "alerts": ["💡 Suggest raise SL: 26500 (lock in profit)"],
        "action": "WATCH"
      }
    ],
    "sector_exposure_pct": {"VNFIN": 35.2, "VNMAT": 42.1},
    "concentration_warnings": ["Sector VNMAT: 42.1% (>40% concentration)"]
  }
}
```

## Backtest output

`backtest_results/run_YYYYMMDD_HHMMSS/` chứa:
- `summary.json` — metrics tất cả configs
- `trades_{config}.csv` — log từng trade
- `equity_curves.csv` — equity theo ngày của mỗi config

Open trade log trong Excel/pandas để phân tích:
- Win rate theo symbol/sector
- Hold time distribution
- Exit reason breakdown (stop_loss/target/rs_drop/end)

## Roadmap

1. **Walk-forward analysis**: optimize threshold trên train period (2 năm), validate trên test (6 tháng)
2. **Earnings calendar filter**: skip mua trước BCTC 1-2 tuần
3. **Per-sector regime**: thay vì 1 market filter, có filter riêng cho mỗi sector RS
4. **Trailing stop logic** mạnh hơn (Chandelier exit)
5. **Telegram alert**: notify khi top pick xuất hiện hoặc stop loss trigger

## Lưu ý

- Tao là AI, không phải tư vấn đầu tư có giấy phép. Mọi logic chỉ là rule-based.
- **Backtest là điều kiện cần để tin scoring**. Nếu m chạy real data và thấy alpha âm → strategy không có edge, đừng dùng tiền thật.
- Profit factor < 1.5 hoặc Sharpe < 0.7 → cần điều chỉnh hoặc abandon.
- Position sizing 2% an toàn cho beginner. Tăng lên 3-5% chỉ khi backtest verified win rate ≥ 50% và profit factor ≥ 2.
- ATR-based SL không dùng được cho stocks IPO < 14 phiên — dùng % SL fallback.
