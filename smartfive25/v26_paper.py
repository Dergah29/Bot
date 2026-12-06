"""V26 persistent paper execution. MARK prices are a fill proxy, not real fills.
Transport pauses and permanent financial halts are independent.
"""
import json
import math
import os
import tempfile
from pathlib import Path
from dataclasses import asdict, dataclass
from .v26_risk import Plan

STATE_VERSION = 1

@dataclass
class Slot:
    plan: Plan
    filled: float = 0.0
    filled_at: float = 0.0
    last: float = 0.0
    uncertain: bool = False

class Paper:
    def __init__(self, equity=100.0, max_positions=2, loss_cap=None,
                 drawdown_pct=0.10, state_path=None, run_config=None):
        if not math.isfinite(equity) or equity <= 0 or not 0 < drawdown_pct <= .10:
            raise ValueError('invalid equity/drawdown')
        cap = min(10.0, equity * .10) if loss_cap is None else float(loss_cap)
        if not math.isfinite(cap) or not 0 < cap <= min(10.0, equity * .10):
            raise ValueError('loss cap exceeds paper safety ceiling')
        self.initial=self.equity=self.peak=equity
        self.max_positions=max_positions
        self.loss_cap=cap
        self.drawdown_pct=drawdown_pct
        self.slots={}
        self.halted=False
        self.history=[]
        self.state_path=Path(state_path) if state_path is not None else None
        self.run_config=run_config or {}
        if self.state_path is not None:
            self.state_path.parent.mkdir(parents=True,exist_ok=True)
            if self.state_path.exists():
                self._restore()
                # No knowledge of fills/exits during downtime. Cancel pending;
                # close previously filled paper positions on first fresh mark,
                # label those exits uncertain (not clean forward-test results).
                self.interrupt('restart')
            else: self.save()

    def snapshot(self):
        return dict(version=STATE_VERSION,initial=self.initial,equity=self.equity,
                    peak=self.peak,max_positions=self.max_positions,
                    loss_cap=self.loss_cap,drawdown_pct=self.drawdown_pct,
                    halted=self.halted,run_config=self.run_config,
                    slots={s:asdict(v) for s,v in self.slots.items()},history=self.history)

    def _restore(self):
        d=json.loads(self.state_path.read_text())
        expected=(STATE_VERSION,self.initial,self.max_positions,self.loss_cap,self.drawdown_pct,self.run_config)
        got=(d['version'],d['initial'],d['max_positions'],d['loss_cap'],d['drawdown_pct'],d['run_config'])
        if got!=expected: raise ValueError('state config/version mismatch; use a new state directory')
        if not all(math.isfinite(d[k]) for k in ('equity','peak')) or d['peak']<max(self.initial,d['equity']):
            raise ValueError('invalid paper equity state')
        if type(d['halted']) is not bool or not isinstance(d['history'],list) or len(d['slots'])>self.max_positions:
            raise ValueError('invalid paper state')
        self.equity=d['equity']; self.peak=d['peak']; self.halted=d['halted']; self.history=d['history']
        for sym,row in d['slots'].items():
            p=Plan(**row['plan'])
            if p.side not in (-1,1) or not all(math.isfinite(x) and x>0 for x in (p.qty,p.entry,p.stop,p.target,p.risk,p.collateral)):
                raise ValueError('invalid restored plan')
            self.slots[sym]=Slot(p,**{k:v for k,v in row.items() if k!='plan'})
        self._check_halt()

    def save(self):
        if self.state_path is None: return
        # Single writer (observer holds process lock). Atomic replacement and
        # fsync: readers see either previous or new complete state, not half JSON.
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=self.state_path.parent,delete=False) as f:
            tmp=f.name
            try:
                json.dump(self.snapshot(),f,allow_nan=False,separators=(',',':'))
                f.flush(); os.fsync(f.fileno())
                os.replace(tmp,self.state_path)
                fd=os.open(self.state_path.parent,os.O_RDONLY)
                try: os.fsync(fd)
                finally: os.close(fd)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)

    def _record(self, event):
        self.history.append(event)
        self.save()
        return event

    @property
    def free(self):
        return self.equity-sum(s.plan.collateral for s in self.slots.values())

    @property
    def remaining_loss_budget(self):
        return max(0.,min(self.equity-self.initial+self.loss_cap,
                          self.equity-self.peak*(1-self.drawdown_pct)))

    def _check_halt(self):
        if self.remaining_loss_budget<=1e-9:
            self.halted=True

    def submit(self, symbol, plan, ts=None):
        reserved=sum(s.plan.risk for s in self.slots.values())
        if (self.halted or any(s.uncertain for s in self.slots.values())
            or symbol in self.slots or len(self.slots)>=self.max_positions
            or plan.collateral>self.free or reserved+plan.risk>min(.02*self.equity,self.remaining_loss_budget)+1e-9):
            return False
        if any(s.plan.side==plan.side for s in self.slots.values()): return False
        if ts is not None and ts>=plan.expires: return False
        self.slots[symbol]=Slot(plan,last=ts or 0)
        self._record(dict(event='paper_conditional',symbol=symbol,ts=ts,plan=asdict(plan)))
        return True

    def interrupt(self, reason, ts=None):
        canceled=[]; uncertain=[]
        for sym,s in list(self.slots.items()):
            if not s.filled:
                del self.slots[sym]; canceled.append(sym)
            elif not s.uncertain:
                s.uncertain=True; uncertain.append(sym)
        if canceled or uncertain:
            return self._record(dict(event='paper_gap',reason=reason,ts=ts,canceled=canceled,uncertain=uncertain))
        return None

    def mark(self,symbol,price,ts,fees):
        s=self.slots.get(symbol)
        if s is None or not math.isfinite(price) or price<=0 or not math.isfinite(ts) or ts<=s.last: return None
        s.last=ts; p=s.plan
        if not s.filled:
            if ts>=p.expires or self.halted or p.side*(price-p.stop)<=0:
                del self.slots[symbol]; return self._record(dict(event='expired_or_invalidated',symbol=symbol,ts=ts))
            if p.side*(price-p.entry)<0: return None
            fill=price*(1+p.side*fees.slip)
            risk=p.qty*(abs(fill-p.stop)+fill*fees.roundtrip)
            if risk>1.1*p.risk:
                del self.slots[symbol]; return self._record(dict(event='entry_gap_rejected',symbol=symbol,ts=ts))
            s.filled=fill; s.filled_at=ts
            return self._record(dict(event='paper_entry',symbol=symbol,ts=ts,price=fill,qty=p.qty))
        stop=p.side*(price-p.stop)<=0
        take=p.side*(price-p.target)>=0
        timeout=ts-s.filled_at>=900
        if not (s.uncertain or stop or take or timeout): return None
        exitprice=price*(1-p.side*fees.slip)
        pnl=p.qty*(p.side*(exitprice-s.filled)-fees.taker*(s.filled+exitprice))
        self.equity+=pnl
        self.peak=max(self.peak,self.equity)
        del self.slots[symbol]
        self._check_halt()
        if self.halted:
            for sym,slot in list(self.slots.items()):
                if not slot.filled: del self.slots[sym]
        return self._record(dict(event='paper_exit',symbol=symbol,ts=ts,
                    reason='stream_gap' if s.uncertain else 'stop' if stop else 'target' if take else 'time',
                    valid=not s.uncertain,price=exitprice,pnl=pnl,equity=self.equity,halted=self.halted))

class StreamGate:
    """Pause globally while any required symbol lacks a fresh mark.
    Discard invalid packets, resume automatically after all fresh marks arrive.
    A gap never sets the permanent financial halt flag.
    """
    def __init__(self,symbols,max_age=5.0):
        self.symbols=set(symbols); self.max_age=max_age
        self.latest={}; self.ready_since=None
    def reset(self):
        self.latest.clear(); self.ready_since=None
    def check(self,now):
        if any(now-ms/1000>self.max_age for _,ms in self.latest.values()):
            self.reset()
            return False
        return True
    @property
    def ready(self):
        return self.ready_since is not None
    def accept(self,sym,price,ms,now):
        if sym not in self.symbols or not math.isfinite(price) or price<=0 or not math.isfinite(ms) or abs(now-ms/1000)>self.max_age:
            return False
        if sym in self.latest and ms<=self.latest[sym][1]: return False
        self.latest[sym]=(price,ms)
        if self.symbols==self.latest.keys() and self.ready_since is None:
            self.ready_since=now
        return True
