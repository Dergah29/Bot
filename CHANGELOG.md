# V25 changelog (vs V24; V24 archive untouched)
- engine: funding also charged on the fill minute; stop/gap/TP checked BEFORE the time exit (removes optimistic bias); Position keeps the funding dict by reference (V24 `funding or {}` silently dropped an empty-but-shared dict); liquidation-distance guard (cross, mmr 0.4 %, must be >= 2 x stop); engine/position (de)serialisation helpers.
- config: validation (live impossible, risk <= 2 %, notional <= 6250, known strategies); per-strategy data requirements (NEEDS); default shadow set S0, S3, S5, S7.
- strategies: single `core()` used by BOTH research and shadow (V24 shadow used a separate S0-only feature function); S6 no longer zero-fills a missing ATR; S5 funding z only with >= 92 settlements.
- replay: one shared replay module (V23 `backtest_v23.py` removed - it had no funding).
- shadow (rewritten): all enabled strategies, one independent virtual account + journal each; 1m catch-up from the last processed minute (V24 lost minutes after >10 min downtime); funding from /fapi/v1/fundingRate at real settlement times, waits up to 15 min for publication, documented premiumIndex fallback, never assumes 0; stale/missing data -> `data_missing:<what>` and no trade; OI timestamp treated as period END (official docs); server-time sync; 418/429 Retry-After; selftest checks every symbol/endpoint and exits 1 on failure (V24 selftest could loop forever); status.json with realized/unrealized PnL per strategy.
- research: `run_strategies_v25.py` adds day-block bootstrap 95 % CI, Sharpe/Sortino (daily), max DD, losing streak, funding per trade.
- tests: 30 (was 23): costs/slippage, funding both sides, stop-before-time, gaps, missed fills, sizing, liquidation, config guards, duplicate signals, loss caps, look-ahead prefix-invariance for EVERY strategy, swing confirmation delay, live-window vs full-history parity, missing-data, shadow restart, downtime catch-up, network failure, stale bar, funding wait/fallback.

## Phases 4–8
- strategies: Q1 (quarter-hour boundary imbalance, 1m proxy), G1 (session VWAP + volume + momentum), D1 (OI/price divergence), pre-registered in research/RULES_V25.md before running. All rejected (see report).
- core returns a typed empty frame; config knob `fill_through_bps` (queue proxy) for sensitivity runs.
- shadow: journals every generated `signal`; D1 supported; refuses research-only Q1/G1 with a clear error; trade history rebuilt from the journal after restart (V25-phase-3 status reset to 0 trades); funding schedule retried if premiumIndex failed at entry (previously funding could be skipped); premiumIndex fallback wrapped.
- research: phase5_analysis.py (regime/high-vol split, quarterly walk-forward), sensitivity_v25.py (2 bps trade-through fills, 4 bps exit slippage).
- tests 38: found and fixed VACUOUS tests (look-ahead tests for S1/S3/G1 previously had zero events; parity test checked one bar that had no signal) — every causality/parity test now asserts it saw events; added deterministic S3 sweep test, rolling 150-hour live-window parity, restart trade-history, funding-schedule block, 48-hour end-to-end shadow run with the real strategy code.

## 2026-12-05
- shadow: market monitor - every minute, for each coin, 1m / 5m / 15m / 1h closed-bar structure (EMA20/50 trend, last two confirmed swing highs/lows, HH/HL vs LH/LL, break state) -> v25_state/market.json (+ market.jsonl history). Monitoring only: it does not change any trade decision. Missing data is shown as data_missing.
- research: S0F = S0 + 15m EMA trend and 5m close/EMA20 confirmation (pre-registered in research/s0f_v25.py). Result: dev -0.005R, holdout +0.135R, 2022-23 +0.037R vs S0 +0.024 / +0.106 / +0.054 -> NOT better overall, gate FAIL; not enabled.
- tests: 39.

## 2026-12-05 (calculation review)
- funding = qty x price at the settlement minute x rate (was entry notional x rate).
- Order carries `qty` (contracts after lot rounding); qty x price == notional (test).
- shadow loads the REAL lot step / min notional from exchangeInfo at start (config values are only fallbacks; logged as `filters` events).
- live OI known-time = period end + 300 s, identical to the research data (parity; previously live was 5 min earlier than research).
- verified by test: TP net = exactly tp_R x R, stop = exactly -1R incl. 6 bps exit cost, loss at stop = risk (1 %), notional <= 6250, liquidation distance >= 2 x stop.
- full strategy re-run after these changes: results unchanged to 3 decimals; 0/11 pass. Tests: 43.
