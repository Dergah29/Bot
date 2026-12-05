"""Execution-cost sensitivity (descriptive): base vs queue proxy (fill needs 2 bps trade-through) vs exit slippage 4 bps."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import numpy as np, pandas as pd
from smartfive25.config import Cfg
from smartfive25.strategies import generate
from smartfive25.replay import replay, funding_map
D = pathlib.Path(sys.argv[1]); rows = []; SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp())
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    A = {}; Fd = {}; Cs = {}
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); A[s] = {k: m1[k].to_numpy(float) for k in 'ohlc'}; A[s]['t'] = m1.t.to_numpy()
        met = pd.read_parquet(D / f'{s}_metrics.parquet'); fu = pd.read_parquet(D / f'{s}_funding.parquet').sort_values('calc_time'); Fd[s] = funding_map(fu)
        for sn in ('S0', 'S2', 'G1'): Cs.setdefault(sn, []).append(generate(m1, met, fu, s, Cfg(), sn))
        del m1
    for sn in Cs:
        C = pd.concat(Cs[sn])
        for name, cfg in (('base', Cfg()), ('fill_through_2bps', Cfg(fill_through_bps=2.0)), ('exit_slip_4bps', Cfg(slip_bps=4.0))):
            T, _ = replay(C, A, Fd, cfg, False, extra)
            parts = (('dev', T[T.t_signal < SPLIT]), ('holdout', T[T.t_signal >= SPLIT])) if quote == 'USDC' else (('indep', T),)
            for per, x in parts: rows.append(dict(strategy=sn, scenario=name, period=per, n=len(x), mean_R=round(x.R.mean(), 3), net_usdc=round(x.usdc.sum(), 1)))
    print(quote, 'done', flush=True)
R = pd.DataFrame(rows); R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'v25_sensitivity.csv', index=False)
print(R.pivot_table(index=['strategy', 'scenario'], columns='period', values='mean_R').round(3).to_string())
