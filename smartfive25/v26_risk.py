"""V26 conservative sizing and READ-ONLY exchange risk audit.
No live execution. New positions are sized against isolated paper collateral;
existing exchange positions use Binance's own mark/liquidation fields.
"""
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class Fees:
    maker: float
    taker: float
    slip: float = 0.0002
    def __post_init__(self):
        if not all(math.isfinite(x) and 0<=x<0.02 for x in (self.maker,self.taker,self.slip)):
            raise ValueError('invalid fee/slippage')
    @property
    def roundtrip(self):
        return 2*(self.taker+self.slip)

@dataclass(frozen=True)
class Plan:
    qty: float
    entry: float
    stop: float
    target: float
    risk: float
    collateral: float
    side: int
    expires: int

def plan(setup, equity, free, fees, step, min_notional, leverage=125,
         max_margin=50.0, max_risk=10.0, mmr=0.004):
    """Paper only, conservative fixed maintenance-rate scenario.
    Leverage is a ceiling, not a reason to enlarge a position. Reserve enough
    isolated collateral for at least twice the modeled stop distance.
    Reject where that collateral cannot be afforded.
    """
    e,s,side=setup.trigger,setup.stop,setup.side
    if not all(math.isfinite(x) for x in (e,s,equity,free,step,min_notional,leverage,max_margin,max_risk,mmr)):
        return None,'nonfinite'
    if side not in (-1,1) or min(e,s,equity,free,step,min_notional,max_margin,max_risk)<=0 or not 1<=leverage<=125 or not 0<=mmr<1:
        return None,'invalid_inputs'
    stop_frac=side*(e-s)/e
    if not 0.001<=stop_frac<=0.015: return None,'stop_distance'
    loss_frac=stop_frac+fees.roundtrip
    if fees.roundtrip/loss_frac>0.35: return None,'cost_too_high'
    risk_budget=min(max_risk,0.01*equity)
    collateral_frac=max(1/leverage,mmr+2*stop_frac+fees.roundtrip)
    # Extra paper collateral reduces effective leverage; never assume exchange
    # initial margin alone can provide this buffer.
    n=min(risk_budget/loss_frac,min(free,max_margin)/collateral_frac)
    qty=math.floor(n/e/step+1e-10)*step
    n=qty*e
    if n<min_notional or qty<=0: return None,'below_exchange_minimum'
    collateral=n*collateral_frac
    risk=n*loss_frac
    # 1.5R net target after estimated two-sided costs.
    tp=e+side*e*(1.5*loss_frac+fees.roundtrip)
    if tp<=0: return None,'bad_target'
    return Plan(qty,e,s,tp,risk,collateral,side,setup.expires),'ok'

def account_audit(broker, symbols):
    """Use a disabled V25 broker. Signed GET only; no keys in returned report.
    Return exchange-reported margin type, fee, liquidation, and exposure.
    No assertion that a cross position's liquidation is independent.
    """
    if broker.live_ok():
        raise ValueError('read-only broker required')
    positions=broker._req('GET','/fapi/v3/positionRisk',signed=True)
    configs=broker._req('GET','/fapi/v1/symbolConfig',signed=True)
    if not isinstance(positions,list) or not isinstance(configs,list):
        raise RuntimeError('account state unavailable')
    bysym={x['symbol']:x for x in configs}
    report={}
    for sym in symbols:
        cfg=bysym.get(sym)
        rates=broker.commission(sym)
        if not cfg or rates is None: raise RuntimeError('margin/fee unavailable: '+sym)
        mode=str(cfg.get('marginType','')).upper()
        if mode not in ('CROSSED','CROSS','ISOLATED'): raise RuntimeError('unknown margin type')
        rows=[]
        for p in positions:
            if p['symbol']!=sym or float(p['positionAmt'])==0: continue
            q=float(p['positionAmt']); mark=float(p['markPrice']); liq=float(p['liquidationPrice'])
            if not math.isfinite(mark) or mark<=0 or not math.isfinite(liq): raise RuntimeError('invalid mark/liquidation')
            distance=((mark-liq)/mark if q>0 else (liq-mark)/mark) if liq>0 else None
            rows.append(dict(qty=q,mark=mark,liquidation=liq,adverse_distance=distance,
                             notional=abs(q*mark),maintenance=float(p.get('maintMargin',0))))
        report[sym]=dict(margin_mode=mode,leverage=int(cfg['leverage']),maker=rates[0],taker=rates[1],
                         positions=rows,has_open_order=bool(broker.open_orders(sym)))
    return report
