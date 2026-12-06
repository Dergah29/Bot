"""Event-driven V26 paper execution; MARK prices are a fill proxy, not actual fills."""
import math
from dataclasses import dataclass

@dataclass
class Slot:
    plan: object
    filled: float = 0.0
    filled_at: int = 0
    last: int = 0

class Paper:
    def __init__(self, equity=100.0, max_positions=2, loss_cap=50.0):
        self.initial=self.equity=equity
        self.max_positions=max_positions
        self.loss_cap=loss_cap
        self.slots={}
        self.halted=False
    @property
    def free(self):
        return self.equity-sum(s.plan.collateral for s in self.slots.values())
    def submit(self, symbol, plan):
        if (self.halted or symbol in self.slots or len(self.slots)>=self.max_positions
            or plan.collateral>self.free or sum(s.plan.risk for s in self.slots.values())+plan.risk>0.02*self.equity):
            return False
        # Do not stack correlated positions in this experiment.
        if any(s.plan.side==plan.side for s in self.slots.values()): return False
        self.slots[symbol]=Slot(plan)
        return True
    def mark(self,symbol,price,ts,fees):
        s=self.slots.get(symbol)
        if s is None or not math.isfinite(price) or price<=0 or ts<=s.last: return None
        s.last=ts; p=s.plan
        if not s.filled:
            if ts>=p.expires or self.halted or p.side*(price-p.stop)<=0:
                del self.slots[symbol]; return dict(event='expired_or_invalidated',symbol=symbol)
            if p.side*(price-p.entry)<0: return None
            fill=price*(1+p.side*fees.slip)
            risk=p.qty*(abs(fill-p.stop)+fill*fees.roundtrip)
            if risk>1.1*p.risk:
                del self.slots[symbol]; return dict(event='entry_gap_rejected',symbol=symbol)
            s.filled=fill; s.filled_at=ts
            return dict(event='paper_entry',symbol=symbol,price=fill,qty=p.qty)
        stop=p.side*(price-p.stop)<=0
        take=p.side*(price-p.target)>=0
        timeout=ts-s.filled_at>=900
        if not (stop or take or timeout): return None
        exitprice=price*(1-p.side*fees.slip)
        pnl=p.qty*(p.side*(exitprice-s.filled)-fees.taker*(s.filled+exitprice))
        self.equity+=pnl
        del self.slots[symbol]
        if self.equity-self.initial<=-self.loss_cap:
            self.halted=True
        return dict(event='paper_exit',symbol=symbol,reason='stop' if stop else 'target' if take else 'time',
                    price=exitprice,pnl=pnl,equity=self.equity)
