"""Single historical replay used by all research scripts (replaces V23 backtest_v23.py and the V24 inline replay)."""
import numpy as np, pandas as pd
from .engine import Engine, Position

def funding_map(fund: pd.DataFrame) -> dict:
    """settlement minute (epoch s, floored) -> rate. Long pays positive rate, short receives."""
    return dict(zip((fund.calc_time.to_numpy() // 60000 * 60).astype(np.int64), fund.last_funding_rate.to_numpy(float)))

def replay(C: pd.DataFrame, A: dict, Fd: dict, cfg, use_limits=False, extra_bps=0.0):
    """C: candidates (avail, sym, side, close, atr, vol_ratio, stop, score, setup); A[sym]: dict of 1m arrays t,o,h,l,c; Fd[sym]: funding_map."""
    eng = Engine(cfg, use_limits=use_limits)
    for t, g in C.groupby('avail', sort=True):
        o = eng.on_candidates(int(t), g.to_dict('records'))
        if o is None: continue
        a = A[o.sym]; i = int(np.searchsorted(a['t'], t))
        if i >= len(a['t']) or a['t'][i] != t: eng.busy_until = -1; eng._log('reject', t=int(t), sym=o.sym, reason='no_minute_data_at_entry'); continue
        pos = Position(o, cfg, Fd.get(o.sym)); res = None
        while res is None and i < len(a['t']):
            if i > 0 and a['t'][i] - a['t'][i - 1] != 60 and pos.state == 'open': eng._log('gap', t=int(a['t'][i]), sym=o.sym)
            res = pos.on_minute(int(a['t'][i]), a['o'][i], a['h'][i], a['l'][i], a['c'][i]); i += 1
        if res is None: eng.busy_until = -1; continue
        if 'R' in res and extra_bps:
            res['net_bps'] -= extra_bps; res['R'] = res['net_bps'] / (res['stop_bps'] + cfg.exit_cost_bps); res['usdc'] = res['net_bps'] / 1e4 * res['notional']
        eng.on_result(res)
    return pd.DataFrame(eng.trades), eng

def replay_multi(C, A, Fd, cfg, extra_bps=0.0):
    """Up to cfg.max_positions concurrent positions (1 per symbol). Each position is simulated independently; research use only
    (use_limits=False: day/week stops and loss cap are not applied, so applying results at entry time leaks nothing)."""
    eng = Engine(cfg, use_limits=False)
    for t, g in C.groupby('avail', sort=True):
        for o in eng.on_candidates_multi(int(t), g.to_dict('records')):
            a = A[o.sym]; i = int(np.searchsorted(a['t'], t))
            if i >= len(a['t']) or a['t'][i] != t: eng.release(o.sym); continue
            pos = Position(o, cfg, Fd.get(o.sym)); res = None
            while res is None and i < len(a['t']): res = pos.on_minute(int(a['t'][i]), a['o'][i], a['h'][i], a['l'][i], a['c'][i]); i += 1
            if res is None: eng.release(o.sym); continue
            if 'R' in res and extra_bps:
                res['net_bps'] -= extra_bps; res['R'] = res['net_bps'] / (res['stop_bps'] + cfg.exit_cost_bps); res['usdc'] = res['net_bps'] / 1e4 * res['notional']
            eng.on_result(res)
    return pd.DataFrame(eng.trades), eng
