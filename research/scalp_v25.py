"""Pre-registered 2026-12-03 BEFORE running: limit-in / limit-out SCALPING on 1m bars (user request).
Signals at 1m close: SC1 micro-momentum (close>EMA9>EMA21 & taker-ratio z(60)>1), SC2 micro-pullback (EMA9>EMA21 & close<EMA9),
SC3 flow-exhaustion fade (taker-ratio z<-2 & close <= prior 15-min low -> LONG), NULL random every 30 min. SHORT = mirror.
Execution: LIMIT entry 1 bp better than the signal close, valid 2 min, fills only on strict trade-through (queue-safe);
LIMIT take-profit at +T bps (maker 0 % on USDC); protective STOP at -S bps (market: taker 4 + slip 2 bps) - kept for safety;
15-min time exit at market. Same minute touching stop and TP -> STOP. One open position per coin.
(T,S) in {(10,10), (15,10), (20,15)}. Result in bps of notional and USDC at 6250 notional (50 USDC x 125). Gate as RULES_V24 (per signal/config)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from numba import njit
from smartfive25.signals import _z
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp())
@njit(cache=True)
def sim(sig, o, h, l, c, T, S, extra):
    n = len(c); out_t = []; out_r = []; i = 0
    while i < n - 20:
        sd = sig[i]
        if sd == 0: i += 1; continue
        lim = c[i] * (1 - sd * 1e-4); j = -1
        for k in range(i + 1, i + 3):
            if (sd == 1 and l[k] < lim) or (sd == -1 and h[k] > lim): j = k; break
        if j < 0: i += 1; continue
        stop = lim * (1 - sd * S * 1e-4); tp = lim * (1 + sd * T * 1e-4); r = np.nan; e = j
        if (sd == 1 and l[j] <= stop) or (sd == -1 and h[j] >= stop): r = -S - 6.0
        else:
            for k in range(j + 1, min(n, j + 16)):
                e = k
                if (sd == 1 and o[k] <= stop) or (sd == -1 and o[k] >= stop): r = sd * (o[k] - lim) / lim * 1e4 - 6.0; break
                if (sd == 1 and l[k] <= stop) or (sd == -1 and h[k] >= stop): r = -S - 6.0; break
                if (sd == 1 and h[k] > tp) or (sd == -1 and l[k] < tp): r = T; break
            if np.isnan(r): r = sd * (c[e] - lim) / lim * 1e4 - 6.0
        out_t.append(i); out_r.append(r - extra); i = e + 1
    return np.array(out_t), np.array(out_r)
def signals(m, name, rng):
    c = m.c.to_numpy(float); e9 = pd.Series(c).ewm(span=9, adjust=False).mean().to_numpy(); e21 = pd.Series(c).ewm(span=21, adjust=False).mean().to_numpy()
    v = m.v.to_numpy(float); x = np.where(v > 0, (2 * m.tb.to_numpy(float) - v) / np.where(v > 0, v, 1), np.nan); z = _z(x, 60)
    lo15 = pd.Series(m.l.to_numpy(float)).rolling(15).min().shift(1).to_numpy(); hi15 = pd.Series(m.h.to_numpy(float)).rolling(15).max().shift(1).to_numpy(); s = np.zeros(len(c), np.int64)
    if name == 'SC1': s[(c > e9) & (e9 > e21) & (z > 1)] = 1; s[(c < e9) & (e9 < e21) & (z < -1)] = -1
    if name == 'SC2': s[(e9 > e21) & (c < e9)] = 1; s[(e9 < e21) & (c > e9)] = -1
    if name == 'SC3': s[(z < -2) & (c <= lo15)] = 1; s[(z > 2) & (c >= hi15)] = -1
    if name == 'NULL': k = np.arange(100, len(c), 30); s[k] = rng.choice(np.array([-1, 1]), len(k))
    return s
D = pathlib.Path(sys.argv[1]); rows = []
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        m = pd.read_parquet(D / f'{b}{quote}_1m.parquet'); o, h, l, c = [m[k].to_numpy(float) for k in 'ohlc']; t = m.t.to_numpy(); rng = np.random.default_rng(1)
        for name in ('SC1', 'SC2', 'SC3', 'NULL'):
            s = signals(m, name, rng)
            for T, S in ((10, 10), (15, 10), (20, 15)):
                ii, rr = sim(s, o, h, l, c, float(T), float(S), extra); tt = t[ii]
                parts = (('dev', tt < SPLIT), ('holdout', tt >= SPLIT)) if quote == 'USDC' else (('indep', tt > 0),)
                for per, mk in parts: rows.append(dict(sym=b, sig=name, T=T, S=S, period=per, n=int(mk.sum()), sum_bps=float(rr[mk].sum()), wins=int((rr[mk] > 0).sum()),
                                                       days=float((tt[mk].max() - tt[mk].min()) / 86400) if mk.any() else 0))
        print(quote, b, 'done', flush=True)
R = pd.DataFrame(rows); A = R.groupby(['sig', 'T', 'S', 'period']).agg(n=('n', 'sum'), sum_bps=('sum_bps', 'sum'), wins=('wins', 'sum'), days=('days', 'max')).reset_index()
A['mean_bps'] = (A.sum_bps / A.n).round(2); A['win'] = (A.wins / A.n).round(3); A['trades_day'] = (A.n / A.days).round(1); A['usdc_per_trade_6250'] = (A.mean_bps * 0.625).round(2)
A['usdc_per_day_6250'] = (A.usdc_per_trade_6250 * A.trades_day).round(1)
P = A.pivot_table(index=['sig', 'T', 'S'], columns='period', values='mean_bps'); P['all_positive'] = (P > 0).all(1)
R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'scalp_raw.csv', index=False); A.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'scalp_summary.csv', index=False)
pd.set_option('display.width', 250); print(A[['sig', 'T', 'S', 'period', 'n', 'trades_day', 'win', 'mean_bps', 'usdc_per_trade_6250', 'usdc_per_day_6250']].to_string(index=False)); print(P.round(2).to_string())
