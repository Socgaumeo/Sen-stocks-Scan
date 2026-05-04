---
name: vnstock API
description: Sources, intervals, tick availability for vnstock 4.0.2
type: reference
---

SURVIVORSHIP BIAS WARNING: TOP50 list được chọn theo liquidity 2026. Stocks đã chết của 2021 (FLC, ROS, AMD, HQC, ITA, TGG) không có trong universe. Real bear market lúc đó có nhiều con -90% và không vào universe khi backtest. Results là upper bound của reality.

Other caveats:
- No transaction cost / slippage trong engine (real life: 0.3-0.5%/trade × 130 trades = ~50% alpha haircut)
- Adjusted prices từ KBS — nếu live trading dùng feed khác có thể ra số khác

How to apply: Recommend cho user TOP50 conservative config khi deploy. Aggressive = volatile, baseline = mediocre VN30, no_filter = no protection.
