"""V24 candidate generators (causal, closed bars only). Each returns a DataFrame: avail, sym, side, close, atr, vol_ratio, stop, score, setup.
`avail` = epoch second of the minute at which the order may first be placed."""
import numpy as np, pandas as pd
from numba import njit
from .signals import asof, _z

def bars(m1, minutes):
    d = m1[['t', 'o', 'h', 'l', 'c', 'v', 'tb']].copy(); d['bt'] = d.t // (60 * minutes) * (60 * minutes)
    g = d.groupby('bt').agg(o=('o', 'first'), h=('h', 'max'), l=('l', 'min'), c=('c', 'last'), v=('v', 'sum'), tb=('tb', 'sum'), n=('t', 'count')).reset_index()
    g = g[g.n == minutes].reset_index(drop=True); g['avail'] = g.bt + 60 * minutes; return g
def ema(x, n): return pd.Series(x).ewm(span=n, adjust=False).mean().to_numpy()
def atr(g, n=14):
    h, l, c = g.h.to_numpy(float), g.l.to_numpy(float), g.c.to_numpy(float); pc = np.r_[c[0], c[:-1]]
    return pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
def adx(g, n=14):
    h, l = g.h.to_numpy(float), g.l.to_numpy(float); up = np.r_[0, np.diff(h)]; dn = np.r_[0, -np.diff(l)]
    pdm = np.where((up > dn) & (up > 0), up, 0.); ndm = np.where((dn > up) & (dn > 0), dn, 0.); a = atr(g, n)
    pdi = 100 * pd.Series(pdm).ewm(alpha=1 / n, adjust=False).mean() / a; ndi = 100 * pd.Series(ndm).ewm(alpha=1 / n, adjust=False).mean() / a
    return (100 * (pdi - ndi).abs() / (pdi + ndi + 1e-12)).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
@njit(cache=True)
def known_swings(h, l, L, R):
    """value of the last two CONFIRMED swing highs/lows at each bar (a pivot at p is known at bar p+R)."""
    n = len(h); H1 = np.full(n, np.nan); H2 = H1.copy(); L1 = H1.copy(); L2 = H1.copy(); a = b = c_ = d = np.nan
    for i in range(n):
        p = i - R
        if p - L >= 0:
            okh = True; okl = True
            for q in range(p - L, p + R + 1):
                if q != p:
                    if h[q] >= h[p]: okh = False
                    if l[q] <= l[p]: okl = False
            if okh: b = a; a = h[p]
            if okl: d = c_; c_ = l[p]
        H1[i] = a; H2[i] = b; L1[i] = c_; L2[i] = d
    return H1, H2, L1, L2
def _out(g, mask, side, stop, a, vr, score, setup, sym):
    m = mask & np.isfinite(stop)
    return pd.DataFrame(dict(avail=g.avail.to_numpy()[m], sym=sym, side=side, close=g.c.to_numpy(float)[m], atr=a[m], vol_ratio=vr[m], stop=stop[m], score=score[m] if np.ndim(score) else score, setup=setup))
@njit(cache=True)
def smart_entry_scan(t, h, l, c, up5, dn5, up1h, dn1h, a5, look, win):
    out_i = []; out_s = []; out_stop = []
    n = len(c); armed = 0; lvl = 0.0; exp = 0; ext = 0.0
    for i in range(look + 1, n):
        if armed != 0:
            if armed == 1: ext = min(ext, l[i])
            else: ext = max(ext, h[i])
            if i > exp: armed = 0
            elif armed == 1 and l[i] <= lvl * 1.0005 and c[i] > lvl and i > exp - win + 1:
                out_i.append(i); out_s.append(1); out_stop.append(ext - 0.1 * a5[i]); armed = 0; continue
            elif armed == -1 and h[i] >= lvl * 0.9995 and c[i] < lvl and i > exp - win + 1:
                out_i.append(i); out_s.append(-1); out_stop.append(ext + 0.1 * a5[i]); armed = 0; continue
        if armed == 0:
            hh = h[i - look:i].max(); ll = l[i - look:i].min()
            if c[i] > hh and up5[i] and up1h[i]: armed = 1; lvl = hh; exp = i + win; ext = l[i]
            elif c[i] < ll and dn5[i] and dn1h[i]: armed = -1; lvl = ll; exp = i + win; ext = h[i]
    return np.array(out_i), np.array(out_s), np.array(out_stop)
def generate(m1, met, fund, sym, cfg, which, rng=None):
    """Research entry point: build all inputs from 1m klines + 5m OI metrics + funding history, then call the SAME core as shadow."""
    mt = ((pd.to_datetime(met.create_time) - pd.Timestamp('1970-01-01')) // pd.Timedelta('1s')).to_numpy().astype(np.int64) + 300   # conservative 5-min publication lag
    k = np.argsort(mt)
    ft = (fund.calc_time.to_numpy() // 1000).astype(np.int64) if fund is not None else np.array([], np.int64)
    fv = fund.last_funding_rate.to_numpy(float) if fund is not None else np.array([])
    return core(bars(m1, 60), bars(m1, 5), m1, mt[k], met.sum_open_interest.to_numpy(float)[k], ft, fv, sym, cfg, which, rng, warmup=500)

def core(g, g5, m1, oi_t, oi_v, f_t, f_v, sym, cfg, which, rng=None, warmup=0):
    """g: closed 1h bars (bt,o,h,l,c,v,tb,avail); g5: closed 5m bars; m1: closed 1m bars (t,o,h,l,c). oi_t/f_t = epoch seconds when the value became KNOWN.
    Missing inputs give NaN features -> no candidate (never zero-filled)."""
    a = atr(g); c = g.c.to_numpy(float); h = g.h.to_numpy(float); l = g.l.to_numpy(float); o = g.o.to_numpy(float); av = g.avail.to_numpy()
    ap = a / c; vr = ap / pd.Series(ap).rolling(480).median().shift(1).to_numpy(); pc = np.r_[np.nan, c[:-1]]
    oi = asof(av, np.asarray(oi_t), oi_v) if len(oi_t) else np.full(len(c), np.nan); oi = np.where(oi > 0, oi, np.nan)
    zp = _z(pd.Series(np.log(c)).diff(4).to_numpy(), 500); zo = _z(pd.Series(np.log(oi)).diff(4).to_numpy(), 500)
    s0L = (zp > cfg.z_thr) & (zo > cfg.z_thr); s0S = (zp < -cfg.z_thr) & (zo > cfg.z_thr); sc0 = np.abs(zp) + zo
    H1, H2, L1, L2 = known_swings(h, l, 3, 3); pH1 = np.r_[np.nan, H1[:-1]]; pL1 = np.r_[np.nan, L1[:-1]]
    up = (H1 > H2) & (L1 > L2); dn = (H1 < H2) & (L1 < L2); nan = np.full(len(c), np.nan); one = np.ones(len(c))
    R = []
    if which in ('S0', 'S7', 'S5'):
        f0 = pd.concat([_out(g, s0L, 1, c - cfg.atr_mult * a, a, vr, sc0, 'S0', sym), _out(g, s0S, -1, c + cfg.atr_mult * a, a, vr, sc0, 'S0', sym)])
    if which == 'S0': R.append(f0)
    if which == 'S1':
        R += [_out(g, up & (c > pH1) & (pc <= pH1), 1, L1 - .1 * a, a, vr, one, 'S1', sym), _out(g, dn & (c < pL1) & (pc >= pL1), -1, H1 + .1 * a, a, vr, one, 'S1', sym)]
    if which == 'S2':
        R += [_out(g, dn & (c > pH1) & (pc <= pH1), 1, L1 - .1 * a, a, vr, one, 'S2', sym), _out(g, up & (c < pL1) & (pc >= pL1), -1, H1 + .1 * a, a, vr, one, 'S2', sym)]
    if which in ('S3', 'S7'):
        eqL = np.abs(L1 - L2) <= .15 * a; eqH = np.abs(H1 - H2) <= .15 * a; mnL = np.fmin(L1, L2); mxH = np.fmax(H1, H2)
        f3 = pd.concat([_out(g, eqL & (l < mnL) & (c > mnL) & (c > o), 1, l - .1 * a, a, vr, one, 'S3', sym), _out(g, eqH & (h > mxH) & (c < mxH) & (c < o), -1, h + .1 * a, a, vr, one, 'S3', sym)])
        if which == 'S3': R.append(f3)
    if which == 'S4':
        v = g.v.to_numpy(float); delta = 2 * g.tb.to_numpy(float) - v; ratio = pd.Series(delta).rolling(20).sum().to_numpy() / pd.Series(v).rolling(20).sum().to_numpy(); zr = _z(ratio, 500)
        hi20 = pd.Series(c).rolling(20).max().shift(1).to_numpy(); lo20 = pd.Series(c).rolling(20).min().shift(1).to_numpy()
        R += [_out(g, (c > hi20) & (zr < -1), -1, c + cfg.atr_mult * a, a, vr, -zr, 'S4', sym), _out(g, (c < lo20) & (zr > 1), 1, c - cfg.atr_mult * a, a, vr, zr, 'S4', sym)]
    if which == 'S5':
        fz = asof(av, np.asarray(f_t), _z(np.asarray(f_v, float), 90)) if len(f_t) > 91 else np.full(len(c), np.nan)
        R.append(f0[np.isin(f0.avail, av[np.abs(fz) < 1.5])].assign(setup='S5'))
    if which == 'S7':
        ad = adx(g); trend_t = set(av[ad > 25]); range_t = set(av[ad < 20])
        R += [f0[f0.avail.isin(trend_t)].assign(setup='S7'), f3[f3.avail.isin(range_t)].assign(setup='S7')]
    if which == 'S6':
        c5 = g5.c.to_numpy(float); e20, e50 = ema(c5, 20), ema(c5, 50); a5 = atr(g5); e200 = ema(c, 200)
        t1 = m1.t.to_numpy() + 60   # decision at the close of each 1m bar
        up5 = asof(t1, g5.avail.to_numpy(), (e20 > e50).astype(float)) == 1; dn5 = asof(t1, g5.avail.to_numpy(), (e20 < e50).astype(float)) == 1
        u1 = asof(t1, av, (c > e200).astype(float)) == 1; d1 = asof(t1, av, (c < e200).astype(float)) == 1; a5m = asof(t1, g5.avail.to_numpy(), a5)
        ii, ss, st = smart_entry_scan(m1.t.to_numpy(), m1.h.to_numpy(float), m1.l.to_numpy(float), m1.c.to_numpy(float), up5, dn5, u1, d1, a5m, 30, 15)   # NaN ATR -> NaN stop -> dropped below (never zero-filled)
        if len(ii):
            ok = np.isfinite(st); ii, ss, st = ii[ok], ss[ok], st[ok]
        if len(ii):
            a1h = asof(t1[ii], av, a); vr1 = asof(t1[ii], av, vr)
            R.append(pd.DataFrame(dict(avail=t1[ii], sym=sym, side=ss, close=m1.c.to_numpy(float)[ii], atr=a1h, vol_ratio=vr1, stop=st, score=1.0, setup='S6')))
    if which == 'Q1':
        t = m1.t.to_numpy(); v = m1.v.to_numpy(float); tb = m1.tb.to_numpy(float); b = (t % 900) == 0
        ib = np.where(v[b] > 0, (2 * tb[b] - v[b]) / np.where(v[b] > 0, v[b], 1), np.nan); zq = _z(ib, 2880)
        tq = t[b] + 60; sd = np.where(zq > 2, 1, np.where(zq < -2, -1, 0)); k = sd != 0
        if k.any():
            ia = np.flatnonzero(b)[k]; a1h = asof(tq[k], av, a); vr1 = asof(tq[k], av, vr); px = m1.c.to_numpy(float)[ia]
            st_ = px - sd[k] * cfg.atr_mult * a1h; ok = np.isfinite(st_)
            R.append(pd.DataFrame(dict(avail=tq[k][ok], sym=sym, side=sd[k][ok], close=px[ok], atr=a1h[ok], vol_ratio=vr1[ok], stop=st_[ok], score=np.abs(zq[k][ok]), setup='Q1')))
    if which == 'G1':
        t = m1.t.to_numpy(); tp_ = (m1.h.to_numpy(float) + m1.l.to_numpy(float) + m1.c.to_numpy(float)) / 3; v = m1.v.to_numpy(float); day = t // 86400
        pv = pd.Series(tp_ * v).groupby(day).cumsum().to_numpy(); vv = pd.Series(v).groupby(day).cumsum().to_numpy(); vw = np.where(vv > 0, pv / np.where(vv > 0, vv, 1), np.nan)
        vwh = asof(av, t + 60, vw)                                   # VWAP known at each 1h close (same UTC day by construction of the 1m stream)
        same_day = asof(av, t + 60, day.astype(float)) == ((av - 1) // 86400)
        vwh = np.where(same_day, vwh, np.nan); pvw = np.r_[np.nan, vwh[:-1]]
        hv = g.v.to_numpy(float); med = pd.Series(hv).rolling(48).median().shift(1).to_numpy(); mom = pd.Series(np.log(c)).diff(4).to_numpy()
        R += [_out(g, (c > vwh) & (pc <= pvw) & (hv > 1.5 * med) & (mom > 0), 1, vwh - .5 * a, a, vr, one, 'G1', sym),
              _out(g, (c < vwh) & (pc >= pvw) & (hv > 1.5 * med) & (mom < 0), -1, vwh + .5 * a, a, vr, one, 'G1', sym)]
    if which == 'D1':
        hi20 = pd.Series(c).rolling(20).max().shift(1).to_numpy(); lo20 = pd.Series(c).rolling(20).min().shift(1).to_numpy()
        R += [_out(g, (c < lo20) & (zo < -1), 1, c - cfg.atr_mult * a, a, vr, -zo, 'D1', sym), _out(g, (c > hi20) & (zo < -1), -1, c + cfg.atr_mult * a, a, vr, -zo, 'D1', sym)]
    if which == 'S0F':
        # pre-registered 2026-12-05: S0 + lower-timeframe confirmation. LONG only if the last CLOSED 15m bar has EMA20>EMA50
        # and the last CLOSED 5m bar closes above its EMA20 (SHORT mirror). 15m bars are built from closed 5m bars.
        if g5 is None or not len(g5): return pd.DataFrame(columns=['avail', 'sym', 'side', 'close', 'atr', 'vol_ratio', 'stop', 'score', 'setup'])
        q = g5.assign(qb=g5.bt // 900 * 900).groupby('qb').agg(c=('c', 'last'), n=('c', 'count')).reset_index(); q = q[q.n == 3]
        c15 = q.c.to_numpy(float); up15 = ema(c15, 20) > ema(c15, 50); a15 = q.qb.to_numpy() + 900
        c5 = g5.c.to_numpy(float); up5 = c5 > ema(c5, 20); dn5 = c5 < ema(c5, 20); a5_ = g5.avail.to_numpy()
        u15 = asof(av, a15, up15.astype(float)); u5 = asof(av, a5_, up5.astype(float)); d5 = asof(av, a5_, dn5.astype(float))
        R += [_out(g, s0L & (u15 == 1) & (u5 == 1), 1, c - cfg.atr_mult * a, a, vr, sc0, 'S0F', sym), _out(g, s0S & (u15 == 0) & (d5 == 1), -1, c + cfg.atr_mult * a, a, vr, sc0, 'S0F', sym)]
    if which == 'N':
        rng = rng or np.random.default_rng(3); m = np.zeros(len(c), bool); m[np.arange(500, len(c), 9)] = True; sd = rng.choice([-1, 1], len(c))
        R += [_out(g, m & (sd == 1), 1, c - cfg.atr_mult * a, a, vr, one, 'N', sym), _out(g, m & (sd == -1), -1, c + cfg.atr_mult * a, a, vr, one, 'N', sym)]
    COLS = ['avail', 'sym', 'side', 'close', 'atr', 'vol_ratio', 'stop', 'score', 'setup']
    R = [x for x in R if len(x)]
    out = pd.concat(R) if R else pd.DataFrame(columns=COLS)
    if len(out) and warmup: out = out[out.avail > av[min(len(av) - 1, warmup)]]
    return out.sort_values('avail').reset_index(drop=True) if len(out) else out
