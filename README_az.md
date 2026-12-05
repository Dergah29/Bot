# SmartFive V25 – SHADOW ONLY (real əmr yoxdur, açar lazım deyil)
Hesabatlar: `V25_FINAL_HESABAT_az.md`, `V25_FAZA2_3_az.md`, `PHASE1_AUDIT_az.md`, `CHANGELOG.md`. Qaydalar: `research/RULES_V24.md`, `research/RULES_V25.md`. Default shadow: S0, S3, S5, S7.

## Quraşdırma (Ubuntu VPS; V24 və canlı botlara toxunmur)
    mkdir -p /opt/sf25 && cd /opt/sf25 && unzip ~/smartfive_v25.zip && cd smartfive_v25
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest tests -q                          # 43 test
    .venv/bin/python -m smartfive25.shadow --selftest            # hər simvol/endpoint PASS/FAIL; FAIL varsa davam etməyin
    nohup .venv/bin/python -m smartfive25.shadow --state ./v25_state > shadow.log 2>&1 &
Bazar monitoru: `v25_state/market.json` (hər coin üçün 1m/5m/15m/1h trend, swing high/low, struktur). Nəticələr: `v25_state/status.json` (hər strategiya: equity, trades, mean_R, realized/unrealized), `journal_<S>.jsonl` (order/trade/reject səbəbi), `shadow.jsonl` (xəta, restart, warn).
Tarixi test: `python research/run_strategies_v25.py /path/to/data` (1m, metrics, funding parquet faylları).

## V24-dən keçid
V24 state faylı V25 ilə uyğun deyil (format dəyişib) – V25 boş state qovluğu ilə başlayır. Geri qayıtmaq: V25 prosesini `kill`, V24 qovluğu dəyişməz qalıb.

## Funding
Backtest və shadow funding-i real settlement vaxtlarında hesablayır (long müsbət dərəcədə ödəyir). Strategiyalar xərc, slippage və funding daxil olmaqla qiymətləndirilir.
