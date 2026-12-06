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

## CANLI rejim (real pul) – `smartfive25/live.py`
Strategiya yalnız S0, risk hər əməliyyatda 0,5 % (real balansdan), marja limiti 50 USDC (125x), 1 mövqe, gündə maks. 2, gün −2R / həftə −4R dayanma,
**ümumi brüt zərər 50 USDC-də qalıcı dayanma**. Açarlar köhnə botun `/root/smartfive-v7-live/runtime/config.json` faylından oxunur (heç yerdə çap olunmur).
    .venv/bin/python -m smartfive25.live --check                       # yalnız oxuyur, heç nə göndərmir
    SMARTFIVE25_LIVE=I_UNDERSTAND_REAL_MONEY_IS_AT_RISK .venv/bin/python -m smartfive25.live --order-test   # 1 uzaq limit + 1 uzaq stop qoyur və ləğv edir
    systemd: smartfive25-live.service (Environment=SMARTFIVE25_LIVE=...; ExecStart=... -m smartfive25.live --live --state /opt/sf25/smartfive_v25/live_state)
Dayandırmaq: `touch /opt/sf25/smartfive_v25/live_state/STOP` (yeni giriş yoxdur, açıq mövqe öz stop/TP-si ilə idarə olunur) və ya `systemctl stop smartfive25-live` (Binance-dəki stop qalır).
Jurnal: `live_state/journal_S0.jsonl` (entry_placed, stop_placed, tp_placed, closed + real PnL), `live_state/status.json`.

### Canlı parametrlər (2026-12-06, istifadəçi tələbi)
Hər əməliyyatda maks. zərər 10 USDC, XALIS −50 USDC-də qalıcı dayanma, gündəlik say limiti yoxdur, eyni anda 2 mövqe (eyni coin-də 1), limit giriş + limit TP 1,5R,
marja ≤ 50 USDC (125x, coin maksimumu). `--trail`: TP 3R, +1R-də stop başabaşa, sonra ən yaxşı qiymətdən 1R geridə izləyir.
Backtest (S0, 10 USDC risk, `research/live_config_v25.py`): 2 mövqe/1,5R TP: +0,51 / +0,78 / +0,57 USDC/əməliyyat (dev/holdout/2022-23), maks. drawdown 142–219 USDC;
trailing: +0,57 / +0,26 / +0,24 – holdout və 2022-23-də daha pis. Heç biri statistik sübut deyil (t ≈ 0,5–1,4).
