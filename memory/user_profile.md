---
name: User profile
description: VN stock market trader/researcher building rule-based scanners and backtest frameworks
type: user
---

User là retail trader/researcher Vietnamese stock market. Đang tự build:
- CANSLIM-based daily scanner cho cổ phiếu HOSE
- Backtest engine để verify trước khi deploy
- Quan tâm thêm phái sinh VN30F1M (futures) khung M5/M15 — chưa bắt đầu code

Capital reference: 200tr VND (initial_capital trong backtest configs)

Phong cách làm việc:
- Tự code, tự test, không thuê dev
- Skeptical về backtest results — luôn hỏi caveats và validate
- Hiểu khái niệm alpha, Sharpe, profit factor, max DD, survivorship bias
- Practical: chỉ deploy thật khi backtest verified
- Đặt threshold rõ: alpha > 0, PF > 1.5, win ≥ 45%, DD < 20%
