"""V26 candidate signals. Research/shadow only. No exchange mutations.
All timestamps are UTC epoch seconds, bar OPEN time. Never consume unfinished bars.
Thresholds are predeclared hypotheses, not optimized parameters.
"""
from dataclasses import dataclass
import math
import numpy as np
import pandas as pd
from .strategies import ema, atr, known_swings

H1_WARMUP = 1000
H1_FETCH = 1200
M5_WARMUP = 250
M5_FETCH = 300

@dataclass(frozen=True)
class Setup:
    symbol: str
    side: int
    decided: int
    trigger: float
    stop: float
    expires: int

def closed(frame, interval, now, minimum=60):
    cols = ['t','o','h','l','c','v']
    d = frame.loc[frame.t + interval <= now, cols].copy().sort_values('t').reset_index(drop=True)
    if len(d) < minimum or not np.isfinite(d.to_numpy(float)).all():
        raise ValueError('missing/nonfinite bars')
    if int(d.t.iloc[-1]) + interval != now // interval * interval:
        raise ValueError('stale bars')
    if (np.diff(d.t.to_numpy()) != interval).any() or (d.t % interval != 0).any():
        raise ValueError('gaps or duplicate bars')
    if ((d[['o','h','l','c']] <= 0).any().any() or (d.v < 0).any()
        or (d.h < d[['o','c','l']].max(axis=1)).any()
        or (d.l > d[['o','c','h']].min(axis=1)).any()):
        raise ValueError('invalid OHLCV')
    return d

def candidate(symbol, h1, m15, m5, m1, now):
    """Return (Setup or None, reason). Require a breakout, later retest and next-price confirmation."""
    try:
        H = closed(h1,3600,now,H1_WARMUP).tail(H1_FETCH); Q = closed(m15,900,now,70)
        F = closed(m5,300,now,M5_WARMUP).tail(M5_FETCH); M = closed(m1,60,now,70)
    except (ValueError, KeyError, TypeError) as e:
        return None, 'data:' + str(e)
    hc = H.c.to_numpy(float); e50 = ema(hc,50); e200 = ema(hc,200)
    side = 1 if hc[-1] > e50[-1] > e200[-1] else -1 if hc[-1] < e50[-1] < e200[-1] else 0
    if not side: return None,'h1_mixed'
    qh, ql = Q.h.to_numpy(float), Q.l.to_numpy(float)
    hi, prevhi, lo, prevlo = known_swings(qh,ql,3,3)
    pivots = [hi[-1],prevhi[-1],lo[-1],prevlo[-1]]
    if not all(math.isfinite(x) for x in pivots): return None,'m15_missing_pivots'
    if not (side*(hi[-1]-prevhi[-1])>0 and side*(lo[-1]-prevlo[-1])>0):
        return None,'m15_structure'
    fc = F.c.to_numpy(float); fa = float(atr(F)[-1]); fv = F.v.to_numpy(float)
    if not (fa>0 and side*(ema(fc,20)[-1]-ema(fc,50)[-1])>0 and side*(fc[-1]-ema(fc,20)[-1])>0):
        return None,'m5_trend'
    if np.median(fv[-21:-1])<=0 or fv[-1]<1.2*np.median(fv[-21:-1]):
        return None,'m5_volume'
    # At the decision bar, seek a prior breakout within 2-6 closed minutes.
    # A retest must occur on a later bar; reject a close back through the level.
    a = float(atr(M)[-1]); last = M.iloc[-1]; n = len(M)
    if not a>0: return None,'m1_atr'
    for j in range(n-3,n-8,-1):
        history=M.iloc[j-20:j]; b=M.iloc[j]
        level=float(history.h.max() if side==1 else history.l.min())
        basevol=float(history.v.median())
        if not (side*(b.c-level)>0.10*a and side*(b.c-b.o)>0.5*a and basevol>0 and b.v>=1.5*basevol):
            continue
        after=M.iloc[j+1:]
        if (side*(after.c-level)<-0.15*a).any(): continue
        retest=after.iloc[:-1]
        touch=(retest.l<=level+0.20*a).any() if side==1 else (retest.h>=level-0.20*a).any()
        if not touch or side*(last.c-level)<=0 or side*(last.c-last.o)<=0: continue
        trigger=float(last.h+0.05*a if side==1 else last.l-0.05*a)
        stop=float(after.l.min()-0.15*a if side==1 else after.h.max()+0.15*a)
        if side*(trigger-level)>1.5*a: continue  # anti-FOMO
        obstacle=hi[-1] if side==1 else lo[-1]
        if side*(obstacle-trigger)>0 and side*(obstacle-trigger)<1.5*abs(trigger-stop):
            continue
        return Setup(symbol,side,int(now),trigger,stop,int(now)+180),'ok'
    return None,'no_confirmed_breakout_retest'
