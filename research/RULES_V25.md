# V25 pre-registration — written 2026-12-03 BEFORE any V25 new-strategy test was run
Engine unchanged from V25 Phase 3 (1 position, max 2 entries/day, maker entry at decision close, 1.5R maker TP, 24 h max hold,
taker 4 + slip 2 bps, funding, lot rounding, liquidation guard, stop 0.3–3 %, cost <= 0.25R). One parameter set each. No tuning.
Data, splits and gate identical to RULES_V24 (dev < 2025-09-01 <= holdout; independent USDT 2022-23 +3 bps).

## Mapping of the requested families to already-tested rules (not re-run as "new")
A sweep+reclaim = S3; B BOS/CHoCH = S1/S2; C order-flow/CVD = S4; E regime+trend = S7 and mtf_trend (exp5–7, negative); F MTF+1m execution = S6.
H hybrid: only allowed from gate-passing components — none passed, so H is NOT built.

## New rules
| id | name | LONG (SHORT = mirror) | decision time | stop |
|---|---|---|---|---|
| Q1 | quarter-hour boundary imbalance (arXiv 2607.09426, 1m proxy) | x = (2·takerBuy − volume)/volume of the FIRST 1m bar after each 15-min boundary; z vs the previous 2880 boundaries (30 days); z > 2 → LONG | close of that 1m bar | 1.5 ATR(1h) |
| G1 | session VWAP + volume + momentum | 1h close crosses above UTC-day VWAP (from 1m typical price × volume), hour volume > 1.5 × median of previous 48 h, 4h return > 0 | 1h close | VWAP − 0.5 ATR(1h) |
| D1 | OI / price divergence | 1h close < prior 20-h low close AND 4h OI change z(500) < −1 (falling OI = long liquidation, not new shorts) → LONG; mirror: new 20-h high with falling OI → SHORT | 1h close | 1.5 ATR(1h) |

## Phase-5 analyses (descriptive, NOT used to select)
- Regime split per trade, causal at signal time on the traded coin: bull = 30-day return > +10 %, bear < −10 %, else sideways; high-vol = ATR%/median(20 d) > 1.4.
- Walk-forward stability: mean R per calendar quarter, share of positive quarters (no parameters are fitted, so WF = out-of-sample consistency).
- Execution sensitivity on the best two by dev t-stat: limit fill requires trade-through by ≥ 2 bps (queue proxy); exit slippage 4 bps instead of 2.
