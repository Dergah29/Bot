"""User idea 2026-12-06 (pre-registered before running): enter on a CONDITIONAL (stop) order in the signal direction instead of a limit.
S0 signal at 1h close; LONG = buy-stop at close + k*ATR, SHORT = sell-stop at close - k*ATR; valid W minutes; fills as taker (4 bps + 2 bps slip, gap -> open).
Stop/TP as before (1.5 ATR from the ENTRY, TP 1.5R maker), 24 h max hold, funding ignored (same for both). k in {0 (limit, baseline), 0.25, 0.5}, W = 240.
Also: same entry type applied to RANDOM signals (null)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from smartfive25.config import Cfg
from smartfive25.strategies import generate
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp()); D = pathlib.Path(sys.argv[1]); cfg = Cfg(); rows = []
def sim(a, c, k, W, extra):
    t, o, h, l, cl = a['t'], a['o'], a['h'], a['l'], a['c']; i = int(np.searchsorted(t, c.avail))
    if i >= len(t) or t[i] != c.avail: return None
    sd = c.side; atr = c.atr
    if k == 0:   # baseline: maker limit at close, 3 min, strict trade-through
        E = c.close; j = next((m for m in range(i, min(i + 3, len(t))) if (l[m] < E if sd == 1 else h[m] > E)), None); ecost = 0.0
    else:
        trig = c.close + sd * k * atr; j = None
        for m in range(i, min(i + W, len(t))):
            if sd == 1 and h[m] >= trig: j = m; E = max(trig, o[m]); break
            if sd == -1 and l[m] <= trig: j = m; E = min(trig, o[m]); break
        ecost = 6.0
    if j is None: return None
    stop = E - sd * 1.5 * atr; sb = sd * (E - stop) / E * 1e4
    if not (30 <= sb <= 300): return None
    R = sb + 6.0 + ecost; tp = E + sd * 1.5 * R / 1e4 * E
    for m in range(j, min(j + 1440, len(t))):
        if m > j and (o[m] <= stop if sd == 1 else o[m] >= stop): return (sd * (o[m] - E) / E * 1e4 - 6 - ecost - extra) / R, c.avail
        if (l[m] <= stop if sd == 1 else h[m] >= stop): return (-(sb + 6) - ecost - extra) / R, c.avail
        if m > j and (h[m] > tp if sd == 1 else l[m] < tp): return (1.5 * R - ecost - extra + ecost) / R if False else (sd * (tp - E) / E * 1e4 - ecost - extra) / R, c.avail
    m = min(j + 1440, len(t) - 1); return (sd * (cl[m] - E) / E * 1e4 - 6 - ecost - extra) / R, c.avail
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); a = {k: m1[k].to_numpy(float) for k in 'ohlc'}; a['t'] = m1.t.to_numpy()
        met = pd.read_parquet(D / f'{s}_metrics.parquet'); fu = pd.read_parquet(D / f'{s}_funding.parquet')
        for name in ('S0', 'N'):
            C = generate(m1, met, fu, s, cfg, name, np.random.default_rng(3))
            for k in (0, 0.25, 0.5):
                busy = -1
                for c in C.itertuples():
                    if c.avail <= busy: continue
                    r = sim(a, c, k, 240, extra)
                    if r is None: continue
                    busy = c.avail + 3600; per = ('dev' if r[1] < SPLIT else 'holdout') if quote == 'USDC' else '2022-23'
                    rows.append(dict(sig=name, k=k, period=per, R=r[0]))
        print(quote, b, flush=True)
R = pd.DataFrame(rows); A = R.groupby(['sig', 'k', 'period']).R.agg(['count', 'mean']).round(3).unstack('period'); print(A.to_string())
R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'stop_entry.csv.gz', index=False)
