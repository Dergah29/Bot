"""Test S0F (S0 + 15m/5m confirmation) vs S0 through the V25 engine; same data/splits/gate."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from smartfive25.config import Cfg
from smartfive25.strategies import generate
from smartfive25.replay import replay, funding_map
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp()); D = pathlib.Path(sys.argv[1]); cfg = Cfg(); rows = []
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    A = {}; Fd = {}; Cs = {'S0': [], 'S0F': []}
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); A[s] = {k: m1[k].to_numpy(float) for k in 'ohlc'}; A[s]['t'] = m1.t.to_numpy()
        met = pd.read_parquet(D / f'{s}_metrics.parquet'); fu = pd.read_parquet(D / f'{s}_funding.parquet').sort_values('calc_time'); Fd[s] = funding_map(fu)
        for sn in Cs: Cs[sn].append(generate(m1, met, fu, s, cfg, sn))
    for sn in Cs:
        T, _ = replay(pd.concat(Cs[sn]), A, Fd, cfg, False, extra)
        parts = (('dev', T[T.t_signal < SPLIT]), ('holdout', T[T.t_signal >= SPLIT])) if quote == 'USDC' else (('indep', T),)
        for per, x in parts:
            d = x.groupby(x.t_signal // 86400).R.agg(['sum', 'count']); m = x.R.mean(); se = np.sqrt(((d['sum'] - m * d['count']) ** 2).sum()) / len(x)
            rows.append(dict(strategy=sn, period=per, n=len(x), mean_R=round(m, 3), t=round(m / se, 2), lcb=round(m - 1.64 * se, 3), win=round((x.R > 0).mean(), 3), net_usdc=round(x.usdc.sum(), 1)))
R = pd.DataFrame(rows); print(R.to_string(index=False)); R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 's0f.csv', index=False)
