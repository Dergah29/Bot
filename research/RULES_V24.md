# V24 pre-registration — written 2026-12-03 BEFORE any V24 strategy was run
Each strategy is tested ALONE through the unchanged V24 engine (1 position, max 2 entries/day, 1.5R maker TP, 24 h max hold,
taker 4 + slip 2 bps exits, funding at real settlement times, lot rounding, stop must be 0.3–3 %, cost <= 0.25R). One parameter set each, no tuning.
Data: USDC-M 2024-01..2026-11 (dev < 2025-09-01 <= holdout) and independent USDT-M 2022-01..2023-12 (+3 bps/trade).
Swings: 1h fractal L=R=3, known 3 bars after the pivot. "Trend up" = last 2 known swing highs AND lows rising (HH+HL); down = LH+LL.
| id | name | LONG rule (SHORT = mirror) | stop |
|---|---|---|---|
| S0 | oi_cont (V23 baseline) | 4h price z>1.5 & 4h OI z>1.5 | 1.5 ATR |
| S1 | ms_bos | trend up & 1h close crosses above last known swing high (BOS) | last swing low − 0.1 ATR |
| S2 | choch | trend DOWN & close crosses above last swing high (CHoCH) | last swing low − 0.1 ATR |
| S3 | sweep_eq | last 2 swing lows equal (|diff| ≤ 0.15 ATR); bar low < both, close > both, bullish bar | bar low − 0.1 ATR |
| S4 | cvd_div | close > prior 20-bar high close & 20-bar taker-delta ratio z(500) < −1 → SHORT (weak breakout) | 1.5 ATR |
| S5 | oi_fund | S0 & |funding z(90 settlements)| < 1.5 (not crowded) | 1.5 ATR |
| S6 | smart_entry | 1h close>EMA200(1h) & 5m EMA20>EMA50; 1m close > prior 30-min high (breakout); within 15 min a 1m bar trades ≤ level+5 bps and closes above level (retest) | lowest low breakout→retest − 0.1 ATR(5m) |
| S7 | regime | ADX(1h)>25 → S0; ADX<20 → S3 | as source |
| N | null | random side every 9th hour | 1.5 ATR |
Gate: dev n ≥ 100, dev LCB(mean R) > 0, holdout mean R > 0, BH q < 0.10 over S0–S7 on holdout, holdout mean > null, independent 2022-23 mean R > 0.
Only gate-passing strategies may be added to the live-candidate playbook (shadow first).
