"""User live config (2026-12-06): fixed 10 USDC risk, no daily trade limit, 2 positions, limit entry, limit TP, trailing stop.
Pre-registered variants (S0 entries, identical data/costs): A base (1 pos, max 2/day, TP 1.5R) | B 2 pos, no day limit, TP 1.5R |
C 2 pos, TP 3R, breakeven at +1R then trail 1R | D 2 pos, no TP (20R), breakeven at +1R then trail 1R."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from smartfive25.config import Cfg
from smartfive25.strategies import generate
from smartfive25.replay import replay, replay_multi, funding_map
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp()); D = pathlib.Path(sys.argv[1]); rows = []
V = dict(A=dict(), B=dict(max_positions=2, max_trades_day=0), C=dict(max_positions=2, max_trades_day=0, tp_R=3.0, trail_be_R=1.0, trail_R=1.0),
         D=dict(max_positions=2, max_trades_day=0, tp_R=20.0, trail_be_R=1.0, trail_R=1.0))
for quote, extra in (('USDC', 0.0), ('USDT', 3.0)):
    A = {}; Fd = {}; Cs = []
    for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
        s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); A[s] = {k: m1[k].to_numpy(float) for k in 'ohlc'}; A[s]['t'] = m1.t.to_numpy()
        met = pd.read_parquet(D / f'{s}_metrics.parquet'); fu = pd.read_parquet(D / f'{s}_funding.parquet').sort_values('calc_time'); Fd[s] = funding_map(fu); Cs.append(generate(m1, met, fu, s, Cfg(), 'S0'))
    C = pd.concat(Cs)
    for name, kw in V.items():
        cfg = Cfg(risk_usdc=10.0, equity=195.0, **kw); T, _ = (replay(C, A, Fd, cfg, False, extra) if name == 'A' else replay_multi(C, A, Fd, cfg, extra))
        parts = (('dev', T[T.t_signal < SPLIT]), ('holdout', T[T.t_signal >= SPLIT])) if quote == 'USDC' else (('2022-23', T),)
        for per, x in parts:
            d = x.groupby(x.t_signal // 86400).usdc.agg(['sum', 'count']); m = x.R.mean(); dr = x.groupby(x.t_signal // 86400).R.agg(['sum', 'count'])
            se = np.sqrt(((dr['sum'] - m * dr['count']) ** 2).sum()) / len(x); eq = np.r_[0, np.cumsum(x.usdc.to_numpy())]
            days = (x.t_signal.max() - x.t_signal.min()) / 86400
            rows.append(dict(var=name, period=per, n=len(x), per_day=round(len(x) / days, 2), mean_R=round(m, 3), t=round(m / se, 2), win=round((x.R > 0).mean(), 3),
                             usdc_per_trade=round(x.usdc.mean(), 2), net_usdc=round(x.usdc.sum(), 1), maxDD_usdc=round((np.maximum.accumulate(eq) - eq).max(), 1),
                             worst_trade=round(x.usdc.min(), 1), exits=x.exit.value_counts(normalize=True).round(2).to_dict()))
R = pd.DataFrame(rows); pd.set_option('display.width', 300); pd.set_option('display.max_colwidth', 90); print(R.to_string(index=False))
R.to_csv(pathlib.Path(__file__).resolve().parent.parent / 'results' / 'live_config_variants.csv', index=False)
