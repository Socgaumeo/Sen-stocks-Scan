---
name: Project status as of 2026-05-03
description: Sen Stocks Scan progress — backtest done, daily scan + futures pending
type: project
---

**Project**: Sen Stocks Scan v2 — CANSLIM scanner cho VN HOSE.

**Done as of 2026-05-03**:
- Setup vnstock 4.0.2 + venv + API key (vnstock_0acf8671851dba60b26830c7816c756f)
- Synthetic verify: pipeline OK
- Real backtest 18mo bull: TOP50 conservative best (alpha +20.1%, Sharpe 2.36, DD -17.4%)
- Bear stress test 2021-01 → 2024-08: filter helps crash (-15% vs -27% no_filter), but misses recovery 2023 badly
- Pushed code to GitHub: https://github.com/Socgaumeo/Sen-stocks-Scan (public)
- Added --start/--end/--cache-suffix flags to sen_backtest_runner.py
- Removed leaked API key fragment from sen_scan_v2.py default

**PENDING tasks**:
1. **Step 3 daily scan** — chưa chạy `sen_scan_v2.py` lần nào. Cần update `memory/sen_portfolio.json` về VND nguyên trước khi chạy lần đầu.
2. **Fix market filter slow re-entry** — bug identified, chưa fix. Cần logic faster CASH→FULL transition (có thể dùng breadth signal — README mention nhưng backtest chưa support).
3. **Futures VN30F1M M5/M15** — paused, đợi user decide: M5 hay M15? Long-only hay cả hai? Capital? Strategy template (ORB/VWAP/momentum)? Tao chưa code gì.

**Why this state**: User đang stress-test strategy trước khi deploy real money.
Bear test cho thấy DD -30% to -36% là realistic — user cần evaluate xem có chịu được không.

**How to apply**: Khi user quay lại, hỏi want to tackle which task first. Không assume.
