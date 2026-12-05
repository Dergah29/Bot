"""Pre-registered 2026-12-03 (user hypothesis: daily extremes form at the day open, then trend). ONE config, no tuning.
ORB2: opening range = 00:00-02:00 UTC high/low (needs all 120 minutes). From 02:00 to 20:00 UTC, first 1m CLOSE above the range high -> LONG,
below the range low -> SHORT (max 1 per side per day). Stop = range midpoint. TP 1.5R maker, max hold 24 h, V25 engine costs/funding/rounding.
Range must be 0.6 %-6 % of price (stop 0.3-3 %). Same gate as RULES_V24."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from smartfive25.config import Cfg
from smartfive25.strategies import bars, atr
from smartfive25.signals import asof
from smartfive25.replay import replay, funding_map
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp())
def cands(m1, sym):
    t = m1.t.to_numpy(); day = t // 86400; sec = t % 86400; c = m1.c.to_numpy(float)
    rng_ = m1[sec < 7200].groupby(day[sec < 7200]).agg(rh=('h', 'max'), rl=('l', 'min'), n=('t', 'count'))
    rng_ = rng_[rng_.n == 120]; d = pd.DataFrame(dict(t=t, day=day, sec=sec, c=c)).join(rng_, on='day')
    w = d[(d.sec >= 7200) & (d.sec < 72000) & d.rh.notna()]; out = []
    for side, cond in ((1, w.c > w.rh), (-1, w.c < w.rl)):
        first = w[cond].groupby('day').head(1)
        out.append(pd.DataFrame(dict(avail=first.t.to_numpy() + 60, sym=sym, side=side, close=first.c.to_numpy(), stop=((first.rh + first.rl) / 2).to_numpy(), score=1.0, setup='ORB2')))
    C = pd.concat(out); g = bars(m1, 60); a = atr(g); ap = a / g.c.to_numpy(float); vr = ap / pd.Series(ap).rolling(480).median().shift(1).to_numpy()
    C['atr'] = asof(C.avail.to_numpy(), g.avail.to_numpy(), a); C['vol_ratio'] = asof(C.avail.to_numpy(), g.avail.to_numpy(), vr); return C.sort_values('avail')
D = pathlib.Path(sys.argv[1]); cfg = Cfg(); rows = []
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    A = {}; Fd = {}; Cs = []
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); A[s] = {k: m1[k].to_numpy(float) for k in 'ohlc'}; A[s]['t'] = m1.t.to_numpy()
        Fd[s] = funding_map(pd.read_parquet(D / f'{s}_funding.parquet')); Cs.append(cands(m1, s))
    T, eng = replay(pd.concat(Cs), A, Fd, cfg, False, extra)
    parts = (('dev', T[T.t_signal < SPLIT]), ('holdout', T[T.t_signal >= SPLIT])) if quote == 'USDC' else (('indep 2022-23', T),)
    for per, x in parts:
        dd = x.groupby(x.t_signal // 86400).R.agg(['sum', 'count']); m = x.R.mean(); se = np.sqrt(((dd['sum'] - m * dd['count']) ** 2).sum()) / len(x)
        rows.append(dict(period=per, n=len(x), per_day=round(len(x) / dd.index.nunique() * len(dd) / max(1, (x.t_signal.max() - x.t_signal.min()) / 86400), 2),
                         mean_R=round(m, 3), t=round(m / se, 2), lcb=round(m - 1.64 * se, 3), win=round((x.R > 0).mean(), 3), usdc_per_trade=round(x.usdc.mean(), 2), net_usdc=round(x.usdc.sum(), 1)))
        if per != 'dev': print(per, x.groupby('sym').R.agg(['count', 'mean']).round(3).to_dict())
    print(quote, {k: v for k, v in eng.rejects.items() if k != 'position_open'})
R = pd.DataFrame(rows); print(R.to_string(index=False)); R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'orb2h.csv', index=False)
