"""Causal features on CLOSED 1h bars. A row is usable only at `avail` (= bar close). No future data: all rolling stats are shifted."""
import numpy as np, pandas as pd

def hourly(m1: pd.DataFrame) -> pd.DataFrame:
    d = m1[['t', 'o', 'h', 'l', 'c']].copy(); d['bt'] = d.t // 3600 * 3600
    g = d.groupby('bt').agg(o=('o', 'first'), h=('h', 'max'), l=('l', 'min'), c=('c', 'last'), n=('t', 'count')).reset_index()
    g = g[g.n == 60].reset_index(drop=True); g['avail'] = g.bt + 3600; return g

def _z(x, w):
    s = pd.Series(x); return ((s - s.rolling(w).mean().shift(1)) / s.rolling(w).std().shift(1)).to_numpy()

def asof(left_t, right_t, right_v):
    idx = np.searchsorted(right_t, left_t, side='right') - 1; out = np.full(len(left_t), np.nan); ok = idx >= 0; out[ok] = np.asarray(right_v, float)[idx[ok]]; return out

def features(h1: pd.DataFrame, oi_avail, oi_val, cfg) -> pd.DataFrame:
    """oi_avail: epoch seconds when each OI snapshot became known (snapshot time + 300 s)."""
    h, l, c = h1.h.to_numpy(float), h1.l.to_numpy(float), h1.c.to_numpy(float); pc = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc))); atr = pd.Series(tr).ewm(alpha=1 / 14, adjust=False).mean().to_numpy()
    oi = asof(h1.avail.to_numpy(), np.asarray(oi_avail), oi_val); oi = np.where(oi > 0, oi, np.nan)
    zp = _z(pd.Series(np.log(c)).diff(4).to_numpy(), cfg.z_win); zo = _z(pd.Series(np.log(oi)).diff(4).to_numpy(), cfg.z_win)
    ap = atr / c; vol_ratio = ap / pd.Series(ap).rolling(480).median().shift(1).to_numpy()
    side = np.zeros(len(c), int); side[(zp > cfg.z_thr) & (zo > cfg.z_thr)] = 1; side[(zp < -cfg.z_thr) & (zo > cfg.z_thr)] = -1
    return pd.DataFrame(dict(avail=h1.avail.to_numpy(), close=c, atr=atr, zp=zp, zo=zo, vol_ratio=vol_ratio, side=side, score=side * zp + zo))
