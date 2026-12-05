"""Decision + risk + trade lifecycle. Used unchanged by research/backtest_v23.py (replay) and smartfive25/shadow.py (live shadow)."""
import json, math, time
from dataclasses import dataclass, asdict
from collections import deque

@dataclass
class Order:
    sym: str; side: int; t: int; limit: float; stop: float; tp: float; notional: float; risk_usdc: float; stop_bps: float; setup: str = 'oi_cont'; eligible: bool = True; qty: float = 0.0   # contracts (base asset), after lot rounding

def liq_distance(equity, notional, mmr):
    """Approximate adverse price move (fraction) that liquidates a single CROSS position: equity + PnL = mmr * notional."""
    return (equity - mmr * notional) / notional if notional > 0 else float('inf')

class Position:
    """Minute-bar lifecycle. Conservative: strict trade-through fills, stop wins ties, gap-through exits at the open."""
    def __init__(self, order: Order, cfg, funding=None):
        self.o = order; self.cfg = cfg; self.state = 'pending'; self.age = 0; self.held = 0; self.t_fill = None
        self.funding = funding if funding is not None else {}; self.fund_bps = 0.0      # funding paid so far (bps of notional, + = cost)
    def _res(self, t, kind, net_bps):
        o = self.o; net_bps = net_bps - self.fund_bps; return dict(sym=o.sym, side=o.side, setup=o.setup, t_signal=o.t, t_fill=self.t_fill, t_exit=t, exit=kind, net_bps=net_bps, stop_bps=o.stop_bps,
                                R=net_bps / (o.stop_bps + self.cfg.exit_cost_bps), usdc=net_bps / 1e4 * o.notional, notional=o.notional, eligible=o.eligible, hold_min=self.held, fund_bps=self.fund_bps)
    def on_minute(self, t, op, hi, lo, cl):
        o = self.o; s = o.side; cost = self.cfg.exit_cost_bps
        if self.state == 'pending':
            if (s == 1 and lo <= o.stop) or (s == -1 and hi >= o.stop): self.state = 'done'; return dict(sym=o.sym, exit='canceled_stop_touched', t_signal=o.t)
            ft = self.cfg.fill_through_bps / 1e4
            if (s == 1 and lo < o.limit * (1 - ft)) or (s == -1 and hi > o.limit * (1 + ft)):
                self.state = 'open'; self.t_fill = t
                r = self.funding.get(t)
                if r is not None: self.fund_bps += s * r * 1e4 * (op / o.limit)   # qty x mark(≈open of settlement minute) x rate
                if (s == 1 and lo <= o.stop) or (s == -1 and hi >= o.stop): self.state = 'done'; return self._res(t, 'stop', -(o.stop_bps + cost))
                return None
            self.age += 1
            if self.age >= self.cfg.ttl_min: self.state = 'done'; return dict(sym=o.sym, exit='unfilled', t_signal=o.t)
            return None
        if self.state == 'open':
            self.held += 1
            r = self.funding.get(t)
            if r is not None: self.fund_bps += s * r * 1e4 * (op / o.limit)   # long pays positive funding, short receives; on qty x mark
            if (s == 1 and op <= o.stop) or (s == -1 and op >= o.stop): self.state = 'done'; return self._res(t, 'stop_gap', s * (op - o.limit) / o.limit * 1e4 - cost)
            if (s == 1 and lo <= o.stop) or (s == -1 and hi >= o.stop): self.state = 'done'; return self._res(t, 'stop', -(o.stop_bps + cost))
            if (s == 1 and hi > o.tp) or (s == -1 and lo < o.tp): self.state = 'done'; return self._res(t, 'tp', s * (o.tp - o.limit) / o.limit * 1e4 - self.cfg.maker_bps)
            if self.held >= self.cfg.max_hold_min: self.state = 'done'; return self._res(t, 'time', s * (cl - o.limit) / o.limit * 1e4 - cost)
        return None

class Engine:
    def __init__(self, cfg, journal=None, use_limits=True):
        self.cfg = cfg; self.journal = journal; self.use_limits = use_limits
        self.equity = cfg.equity; self.gross_loss = 0.0; self.halted = False; self.busy_until = -1
        self.day = {}; self.dayR = {}; self.weekR = {}; self.last = deque(maxlen=cfg.kill_n); self.trades = []; self.rejects = {}; self.last_signal_t = -1
    def _log(self, kind, **kw):
        if kind == 'reject': self.rejects[kw['reason']] = self.rejects.get(kw['reason'], 0) + 1
        if self.journal: self.journal(dict(kind=kind, **kw))
    def setup_live_ok(self):
        return not (len(self.last) >= self.cfg.kill_n and sum(self.last) / len(self.last) <= 0)
    def plan(self, sym, side, t, close, atr, vol_ratio, stop=None, setup='oi_cont'):
        """returns (Order|None, reason). `stop` = structural stop price from the strategy; default 1.5 x ATR(1h)."""
        c = self.cfg
        if stop is None or stop != stop: stop = close - side * c.atr_mult * atr
        sf = side * (close - stop) / close
        if not (atr == atr and math.isfinite(stop)): return None, 'no_atr'
        if not (c.stop_min <= sf <= c.stop_max): return None, 'stop_out_of_range'
        sb = sf * 1e4
        if c.exit_cost_bps / (sb + c.exit_cost_bps) > c.max_cost_R: return None, 'cost_above_0.25R'
        risk = self.equity * c.risk_pct * (0.5 if (vol_ratio == vol_ratio and vol_ratio > c.vol_halve) else 1.0)
        notional = min(c.max_notional, risk / ((sb + c.exit_cost_bps) / 1e4)); risk = notional * (sb + c.exit_cost_bps) / 1e4
        base = sym[:-4]; step = c.qty_step.get(base, 0.0)
        if step: notional = math.floor(notional / close / step + 1e-9) * step * close
        if notional < c.min_notional.get(base, 5.0): return None, 'below_min_notional_after_rounding'
        risk = notional * (sb + c.exit_cost_bps) / 1e4
        if liq_distance(self.equity, notional, c.mmr) < c.liq_buffer * sf: return None, 'liquidation_too_close'
        tp = close + side * c.tp_R * (abs(close - stop) + close * c.exit_cost_bps / 1e4)
        return Order(sym, side, t, close, stop, tp, notional, risk, sb, setup, True, round(notional / close, 10)), 'ok'
    def on_candidates(self, t, cands):
        """cands: list of dict(sym, side, close, atr, vol_ratio, score), all known at time t. Returns an Order or None."""
        c = self.cfg; day = t // 86400; week = (t // 86400 + 3) // 7
        if t <= self.last_signal_t: self._log('reject', t=t, sym='*', reason='already_processed'); return None
        self.last_signal_t = t
        for cd in sorted(cands, key=lambda x: -x['score']):
            if t <= self.busy_until: self._log('reject', t=t, sym=cd['sym'], reason='position_open'); continue
            if self.use_limits:
                if self.halted: self._log('reject', t=t, sym=cd['sym'], reason='loss_cap_halt'); continue
                if self.dayR.get(day, 0) <= c.day_stop_R: self._log('reject', t=t, sym=cd['sym'], reason='day_stop_-2R'); continue
                if self.weekR.get(week, 0) <= c.week_stop_R: self._log('reject', t=t, sym=cd['sym'], reason='week_stop_-4R'); continue
            if self.day.get(day, 0) >= c.max_trades_day: self._log('reject', t=t, sym=cd['sym'], reason='max_trades_day'); continue
            o, why = self.plan(cd['sym'], cd['side'], t, cd['close'], cd['atr'], cd.get('vol_ratio', float('nan')), cd.get('stop'), cd.get('setup', 'oi_cont'))
            if o is None: self._log('reject', t=t, sym=cd['sym'], reason=why); continue
            o.eligible = (not self.use_limits) or self.setup_live_ok()
            self.busy_until = 1 << 62; self._log('order', **asdict(o)); return o
        return None
    def on_result(self, res):
        if 'R' not in res: self.busy_until = -1; self._log('no_fill', **res); return
        day = res['t_signal'] // 86400; week = (day + 3) // 7
        self.day[day] = self.day.get(day, 0) + 1; self.busy_until = res['t_exit']; self.last.append(res['R'])
        if res['eligible']:
            self.dayR[day] = self.dayR.get(day, 0) + res['R']; self.weekR[week] = self.weekR.get(week, 0) + res['R']
            if self.use_limits: self.equity += res['usdc']
            if res['usdc'] < 0: self.gross_loss += -res['usdc']
            if self.use_limits and self.gross_loss >= self.cfg.loss_cap and not self.halted: self.halted = True; self._log('halt', t=res['t_exit'], reason='cumulative_gross_loss_cap', gross_loss=self.gross_loss)
        self.trades.append(res); self._log('trade', **res)
    def state(self): return dict(rejects=self.rejects, last_signal_t=self.last_signal_t, equity=self.equity, gross_loss=self.gross_loss, halted=self.halted, busy_until=self.busy_until, day=self.day, dayR=self.dayR, weekR=self.weekR, last=list(self.last))

def engine_restore(eng, d):
    eng.equity = d['equity']; eng.gross_loss = d['gross_loss']; eng.halted = d['halted']; eng.last.extend(d['last'])
    eng.last_signal_t = d.get('last_signal_t', -1); eng.rejects = dict(d.get('rejects', {}))
    for k in ('day', 'dayR', 'weekR'): setattr(eng, k, {int(a): b for a, b in d[k].items()})

def position_dump(p):
    return dict(order=asdict(p.o), state=p.state, age=p.age, held=p.held, t_fill=p.t_fill, fund_bps=p.fund_bps)

def position_load(d, cfg, funding=None):
    p = Position(Order(**d['order']), cfg, funding); p.state, p.age, p.held, p.t_fill, p.fund_bps = d['state'], d['age'], d['held'], d['t_fill'], d['fund_bps']; return p
