---
name: GitHub repo
description: Sen-stocks-Scan public repo with all source code
type: reference
---

Ignored (không có trên git, regenerable local):
- .venv/
- cache_backtest/ and cache_backtest_*/ (parquet OHLCV cache)
- backtest_results/ (per-run JSON + CSV trade logs)
- __pycache__, .DS_Store

Note: User chỉ commit source code, không commit data/results. Mỗi máy phải:
1. Clone
2. Setup venv + install deps (`uv venv .venv --python 3.12` then `uv pip install --python .venv/bin/python vnstock vnai pandas numpy pyarrow`)
3. Set API key (`change_api_key('vnstock_0acf8671851dba60b26830c7816c756f')` hoặc env var `VNSTOCK_API_KEY`)
4. Re-fetch data khi cần backtest (cache rebuild ~5-10 phút lần đầu)
