"""Phase 5 (descriptive, not used for selection): regime split and quarterly walk-forward stability for every strategy.
    python research/phase5_analysis.py /path/to/data"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from smartfive25.strategies import bars, atr
D = pathlib.Path(sys.argv[1]); OUT = pathlib.Path(__file__).resolve().parent.parent / 'results'
T = pd.read_csv(OUT / 'v25_trades.csv.gz'); lab = []
for (period, sym), g in T.groupby(['period', 'sym']):
    m1 = pd.read_parquet(D / f'{sym}_1m.parquet', columns=['t', 'o', 'h', 'l', 'c', 'v', 'tb']); h = bars(m1, 60); c = h.c.to_numpy(float); a = atr(h) / c
    r30 = pd.Series(np.log(c)).diff(720).to_numpy(); vr = a / pd.Series(a).rolling(480).median().shift(1).to_numpy()
    reg = np.where(r30 > np.log(1.1), 'bull', np.where(r30 < np.log(0.9), 'bear', 'sideways')); hv = vr > 1.4
    idx = np.searchsorted(h.avail.to_numpy(), g.t_signal.to_numpy(), side='right') - 1      # last CLOSED hour at signal time
    gg = g.copy(); gg['regime'] = np.where(idx >= 0, reg[np.maximum(idx, 0)], 'na'); gg['highvol'] = np.where(idx >= 0, hv[np.maximum(idx, 0)], False); lab.append(gg)
L = pd.concat(lab); L['quarter'] = pd.to_datetime(L.t_signal, unit='s').dt.to_period('Q').astype(str)
reg = L.groupby(['strategy', 'regime']).R.agg(['count', 'mean']).round(3).unstack('regime'); vol = L.groupby(['strategy', 'highvol']).R.agg(['count', 'mean']).round(3).unstack('highvol')
q = L.groupby(['strategy', 'quarter']).R.mean().unstack('quarter'); wf = pd.DataFrame(dict(quarters=q.notna().sum(1), pos_quarters=(q > 0).sum(1), share_pos=((q > 0).sum(1) / q.notna().sum(1)).round(2),
                                                                                        worst_q=q.min(1).round(3), best_q=q.max(1).round(3)))
reg.to_csv(OUT / 'v25_regime.csv'); vol.to_csv(OUT / 'v25_highvol.csv'); q.round(3).to_csv(OUT / 'v25_quarterly.csv'); wf.to_csv(OUT / 'v25_walkforward.csv')
pd.set_option('display.width', 250); print(reg.to_string()); print(vol.to_string()); print(wf.to_string())
