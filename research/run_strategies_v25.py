"""Re-runs the pre-registered S0..S7 + null through the V25 engine (shared replay, funding, liquidation check, stop-before-time-exit).
    python research/run_strategies_v25.py /path/to/data"""
import sys, pathlib, time; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd
from scipy import stats
from smartfive25.config import Cfg
from smartfive25.strategies import generate
from smartfive25.replay import replay, funding_map
SPLIT = int(pd.Timestamp('2025-09-01', tz='UTC').timestamp()); STRATS = ['S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S6', 'S7', 'Q1', 'G1', 'D1', 'N']   # BH over all 11
def st(T, days, B=2000, seed=0):
    if len(T) < 5: return dict(n=len(T))
    x = T.R.to_numpy(); day = (T.t_signal // 86400).to_numpy(); d = pd.DataFrame(dict(d=day, x=x)).groupby('d').x.agg(['sum', 'count'])
    m = x.mean(); se = np.sqrt(((d['sum'] - m * d['count']) ** 2).sum()) / len(x)
    rng = np.random.default_rng(seed); ds = d.index.to_numpy(); S = d['sum'].to_numpy(); Cn = d['count'].to_numpy()   # day-block bootstrap of mean R
    bs = [S[k].sum() / Cn[k].sum() for k in (rng.integers(0, len(ds), len(ds)) for _ in range(B))]
    eq = np.r_[0, np.cumsum(T.usdc.to_numpy())]; dr = pd.Series(T.usdc.to_numpy()).groupby(day).sum()
    s = w = 0
    for v in x: s = s + 1 if v <= 0 else 0; w = max(w, s)
    return dict(n=len(x), per_day=round(len(x) / days, 2), mean_R=m, se=se, t=m / se, ci95_lo=np.percentile(bs, 2.5), ci95_hi=np.percentile(bs, 97.5),
                win=(x > 0).mean(), avg_win_R=x[x > 0].mean(), avg_loss_R=x[x <= 0].mean(), pf=x[x > 0].sum() / max(1e-9, -x[x <= 0].sum()),
                net_usdc=T.usdc.sum(), maxDD_usdc=(np.maximum.accumulate(eq) - eq).max(), streak=w,
                sharpe_d=dr.mean() / dr.std() * np.sqrt(365) if dr.std() > 0 else np.nan, sortino_d=dr.mean() / dr[dr < 0].std() * np.sqrt(365) if (dr < 0).sum() > 1 else np.nan,
                fund_bps=T.fund_bps.mean())
if __name__ == '__main__':
    D = pathlib.Path(sys.argv[1]); cfg = Cfg(); out = pathlib.Path(__file__).resolve().parent.parent / 'results'; out.mkdir(exist_ok=True); rows = []; allT = []
    for period, quote, extra, days in (('USDC', 'USDC', 0.0, None), ('INDEP', 'USDT', 3.0, 700)):
        A = {}; Fd = {}; M = {}; Fu = {}; M1 = {}
        for b in ('BTC', 'ETH', 'SOL', 'BNB', 'XRP'):
            s = b + quote; m1 = pd.read_parquet(D / f'{s}_1m.parquet'); M1[s] = m1; A[s] = {k: m1[k].to_numpy(float) for k in 'ohlc'}; A[s]['t'] = m1.t.to_numpy()
            M[s] = pd.read_parquet(D / f'{s}_metrics.parquet'); Fu[s] = pd.read_parquet(D / f'{s}_funding.parquet').sort_values('calc_time'); Fd[s] = funding_map(Fu[s])
        for sn in STRATS:
            t0 = time.time(); C = pd.concat([generate(M1[s], M[s], Fu[s], s, cfg, sn, np.random.default_rng(3)) for s in M1])
            T, eng = replay(C, A, Fd, cfg, False, extra); T['strategy'] = sn; T['period'] = period; allT.append(T)
            if period == 'USDC':
                rows.append(dict(period='dev', strategy=sn, **st(T[T.t_signal < SPLIT], 540))); rows.append(dict(period='holdout', strategy=sn, **st(T[T.t_signal >= SPLIT], 455)))
            else: rows.append(dict(period='indep', strategy=sn, **st(T, days)))
            print(period, sn, 'cands', len(C), 'trades', len(T), {k: v for k, v in eng.rejects.items() if k != 'position_open'}, f'{time.time() - t0:.0f}s', flush=True)
        del M1, A
    R = pd.DataFrame(rows); pd.concat(allT).to_csv(out / 'v25_trades.csv.gz', index=False)
    H = R[(R.period == 'holdout') & (R.strategy != 'N')].copy(); H['p'] = stats.norm.sf(H.t.fillna(0)); n = len(H); o_ = np.argsort(H.p.to_numpy())
    q = np.empty(n); q[o_] = np.minimum.accumulate((H.p.to_numpy()[o_] * n / (np.arange(n) + 1))[::-1])[::-1]; qm = dict(zip(H.strategy, np.minimum(q, 1)))
    G = []
    for sn in STRATS[:-1]:
        g = R.set_index(['period', 'strategy']); d, h, i = g.loc[('dev', sn)], g.loc[('holdout', sn)], g.loc[('indep', sn)]; nh = g.loc[('holdout', 'N')]
        chk = dict(dev_n=d.n >= 100, dev_lcb=(d.mean_R - 1.64 * d.se) > 0, hold_pos=h.mean_R > 0, bh=qm[sn] < .10, beats_null=h.mean_R > nh.mean_R, indep_pos=i.mean_R > 0)
        G.append(dict(strategy=sn, PASS=all(bool(v) for v in chk.values()), dev_lcb_R=round(d.mean_R - 1.64 * d.se, 3), hold_R=round(h.mean_R, 3), bh_q=round(qm[sn], 3), indep_R=round(i.mean_R, 3), **{k: bool(v) for k, v in chk.items()}))
    G = pd.DataFrame(G); R.to_csv(out / 'v25_strategy_stats.csv', index=False); G.to_csv(out / 'v25_gate.csv', index=False); pd.set_option('display.width', 300)
    print(R.round(3).to_string(index=False)); print(G.to_string(index=False))
