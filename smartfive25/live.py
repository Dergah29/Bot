"""SmartFive V25 LIVE runner (real orders). Strategy S0 only, risk 0.5 % per trade, permanent stop at 50 USDC cumulative gross loss.

    python -m smartfive25.live --check                 # read-only: keys, balance, mode, positions, filters. Sends NOTHING.
    python -m smartfive25.live --order-test            # places ONE post-only limit 3 % away from price (never fills) and cancels it, + one far algo stop, cancels it
    SMARTFIVE25_LIVE=I_UNDERSTAND_REAL_MONEY_IS_AT_RISK python -m smartfive25.live --live --state ./live_state

Order lifecycle per trade (all client ids start with 'sf25'):
  1. post-only LIMIT entry at the signal close (GTX; if it would cross, Binance rejects it -> no trade), valid 3 minutes
  2. as soon as ANY quantity is filled: reduce-only STOP_MARKET for the filled quantity via the Algo service; when more fills, a new stop
     for the total is CONFIRMED first and only then the old one canceled. Stop cannot be placed -> immediate market close + technical halt
  3. entry fully filled or expired: post-only reduce-only LIMIT take-profit at +1.5R (would cross -> market close, profit side)
  4. every 5 s: position size, stop status (re-placed if it vanished), TP; after 24 h -> market close
  5. position 0 -> leftover orders canceled, real PnL = realized PnL + commissions + funding from /fapi/v1/income
Unknown order states are never guessed: after 90 s of UNKNOWN the position is flattened and the bot halts (manual restart needed).
A foreign position or foreign open order on a traded symbol blocks the bot."""
import argparse, json, os, pathlib, sys, time
from dataclasses import asdict
from .config import Cfg
from .engine import Order
from .shadow import Shadow, BinanceFeed, FeedError
from .broker import Broker, load_keys, MAINNET, TESTNET, Uncertain, LiveDisabled

def live_cfg(symbols=None, trail=False):
    """User settings 2026-12-06: max loss 10 USDC per trade, stop forever at NET -50 USDC, no daily trade-count limit, up to 2 positions, limit in / limit TP.
    trail=True: TP 3R, stop to breakeven at +1R, then trails 1R behind the best price (backtest: worse than the plain 1.5R TP - see README)."""
    kw = dict(tp_R=3.0, trail_be_R=1.0, trail_R=1.0) if trail else {}
    return Cfg(symbols=tuple(symbols or ('BTCUSDC', 'ETHUSDC', 'SOLUSDC', 'BNBUSDC', 'XRPUSDC')), strategies=('S0',), risk_usdc=10.0, loss_cap=50.0, loss_cap_mode='net',
               max_positions=2, max_trades_day=0, monitor=False, **kw)

class LiveTrader:
    """Exchange-side lifecycle of ONE trade at a time. Broker-agnostic (tests use a fake broker)."""
    UNKNOWN_LIMIT_S = 90
    def __init__(self, broker, cfg, log):
        self.b = broker; self.cfg = cfg; self.log = log; self.t = None; self.halted = None
    # ---------------- persistence ----------------
    def dump(self): return dict(trade=self.t, halted=self.halted)
    def load(self, d): self.t = d.get('trade'); self.halted = d.get('halted')
    # ---------------- helpers ----------------
    def _halt(self, reason, now):
        self.halted = dict(reason=reason, t=now); self.log(dict(kind='halt', t=now, reason='technical:' + reason))
    def _emergency(self, reason, now):
        t = self.t; self.log(dict(kind='emergency', t=now, reason=reason, sym=t['sym']))
        for cid, algo in [(t['entry_cid'], False)] + [(c, True) for c in t['stops']] + ([(t['tp_cid'], False)] if t.get('tp_cid') else []):
            try: self.b.cancel(t['sym'], cid, algo)
            except Exception as e: self.log(dict(kind='error', t=now, err=repr(e)[:200]))
        try:
            q = self.b.positions().get(t['sym'], {}).get('qty', 0.0)
            if abs(q) > 0: self.b.market_close(t['sym'], 1 if q > 0 else -1, abs(q), f"{t['base']}-x")
        except Exception as e: self.log(dict(kind='error', t=now, err='EMERGENCY CLOSE FAILED - CHECK BINANCE MANUALLY: ' + repr(e)[:200]))
        t['phase'] = 'closing'; t['exit'] = 'emergency'; self._halt(reason, now)
    def _protect(self, qty, now):
        """make the reduce-only stop cover `qty`: new stop first (confirmed), then cancel the old ones."""
        t = self.t; t['stop_n'] = t.get('stop_n', 0) + 1; cid = f"{t['base']}-s{t['stop_n']}"      # never reuse a clientAlgoId
        try: r = self.b.stop(t['sym'], t['side'], qty, t['stop'], cid)
        except Uncertain:
            st = self.b.algo(cid); r = dict(ok=st['status'] in ('NEW',), code='uncertain->' + st['status'])
        if not r['ok']:
            self.log(dict(kind='error', t=now, reason='stop_rejected', code=r.get('code'), msg=r.get('msg'))); self._emergency('stop_not_placed', now); return False
        old = list(t['stops']); t['stops'].append(cid); t['stop_qty'] = qty
        for c in old: self.b.cancel(t['sym'], c, True)
        t['stops'] = [cid]; self.log(dict(kind='stop_placed', t=now, cid=cid, qty=qty, trigger=t['stop'])); return True
    # ---------------- entry ----------------
    def open(self, o: Order, now):
        if self.halted: self.log(dict(kind='reject', t=now, sym=o.sym, reason='technical_halt')); return False
        try:                                                                       # manual trading on the same account: never mix with a foreign position/order
            pos = self.b.positions().get(o.sym, {}).get('qty', 0.0); oo = [x for x in self.b.open_orders(o.sym) if not x['cid'].startswith('sf25')]
        except Exception as e: self.log(dict(kind='reject', t=now, sym=o.sym, reason='account_state_unknown')); return False
        if abs(pos) > 0 or oo: self.log(dict(kind='reject', t=now, sym=o.sym, reason='foreign_position_or_order', qty=pos, orders=len(oo))); return False
        base = f'sf25-{o.sym[:3]}-{int(o.t) // 60 % 10**7}'
        self.t = dict(phase='pending', sym=o.sym, side=o.side, base=base, entry_cid=base + '-e', stops=[], tp_cid=None, stop=o.stop, tp=o.tp, qty=o.qty,
                      order=asdict(o), t_placed=now, t_fill=None, filled=0.0, stop_qty=0.0, unknown_since=None, exit=None)
        try: r = self.b.entry(o.sym, o.side, o.qty, o.limit, self.t['entry_cid'])
        except Uncertain as e: self.log(dict(kind='warn', t=now, reason='entry_uncertain', err=str(e)[:120])); return True     # resolved by polling
        except LiveDisabled as e: self.log(dict(kind='reject', t=now, sym=o.sym, reason='live_disabled')); self.t = None; return False
        if not r['ok']:
            self.log(dict(kind='reject', t=now, sym=o.sym, reason=f"entry_rejected:{r['code']}:{r['msg']}")); self.t = None; return False
        self.log(dict(kind='entry_placed', t=now, sym=o.sym, side=o.side, qty=r['qty'], price=r['price'], stop=o.stop, tp=o.tp)); return True
    # ---------------- polling ----------------
    def poll(self, now):
        """returns a finished-trade result dict for the engine, a dict(no_fill) or None."""
        t = self.t
        if t is None: return None
        try:
            if t['phase'] == 'pending': return self._poll_pending(now)
            if t['phase'] in ('open', 'closing'): return self._poll_open(now)
        except (RuntimeError, Uncertain) as e:
            self.log(dict(kind='error', t=now, err=repr(e)[:200]))
            t['unknown_since'] = t['unknown_since'] or now
            if now - t['unknown_since'] > self.UNKNOWN_LIMIT_S and t['phase'] != 'closing': self._emergency('exchange_state_unknown_90s', now)
        return None
    def _poll_pending(self, now):
        t = self.t; st = self.b.order(t['sym'], t['entry_cid'])
        if st['status'] == 'UNKNOWN' or (st['status'] == 'NOT_FOUND' and now - t['t_placed'] < 30):
            t['unknown_since'] = t['unknown_since'] or now
            if now - t['unknown_since'] > self.UNKNOWN_LIMIT_S: self._emergency('entry_state_unknown_90s', now)
            return None
        t['unknown_since'] = None
        if st['status'] == 'NOT_FOUND':                                   # never reached the exchange
            self.log(dict(kind='no_fill', t=now, reason='entry_not_found')); self.t = None; return dict(exit='unfilled', t_signal=t['order']['t'], sym=t['sym'])
        ex = st['executed']
        if ex > t['stop_qty'] + 1e-12:
            if t['t_fill'] is None: t['t_fill'] = now; t['fill_px'] = st['avg']
            t['filled'] = ex
            if not self._protect(ex, now): return None
        if st['status'] in ('NEW', 'PARTIALLY_FILLED') and now - t['t_placed'] >= self.cfg.ttl_min * 60 and not t.get('cancel_sent'):
            self.b.cancel(t['sym'], t['entry_cid']); t['cancel_sent'] = True; return None
        if st['status'] == 'FILLED' or (st['status'] in ('CANCELED', 'EXPIRED', 'REJECTED') and ex > 0):
            t['phase'] = 'open'; t['filled'] = ex; t['fill_px'] = st['avg'] or t.get('fill_px'); return self._place_tp(now)
        if st['status'] in ('CANCELED', 'EXPIRED', 'REJECTED'):
            self.log(dict(kind='no_fill', t=now, reason='entry_' + st['status'].lower())); self.t = None; return dict(exit='unfilled', t_signal=t['order']['t'], sym=t['sym'])
        return None
    def _place_tp(self, now):
        t = self.t; t['tp_cid'] = t['base'] + '-tp'
        try: r = self.b.tp(t['sym'], t['side'], t['filled'], t['tp'], t['tp_cid'])
        except Uncertain: return None                                           # checked again through order status later
        if not r['ok']:
            if r.get('code') == -5022:                                          # TP would cross = price already beyond TP -> take it
                self.b.market_close(t['sym'], t['side'], t['filled'], t['base'] + '-x'); t['phase'] = 'closing'; t['exit'] = 'tp_market'
            else: self.log(dict(kind='error', t=now, reason='tp_rejected', code=r.get('code'), msg=r.get('msg'))); t['tp_cid'] = None
        else: self.log(dict(kind='tp_placed', t=now, price=r['price'], qty=t['filled']))
        return None
    def _poll_open(self, now):
        t = self.t; pos = self.b.positions().get(t['sym'], {}).get('qty', 0.0); t['unknown_since'] = None
        if abs(pos) == 0: return self._finish(now)
        if t['phase'] == 'open' and self.cfg.trail_be_R and t['stops']:
            mark = self.b.positions().get(t['sym'], {}).get('mark', 0.0)
            if mark > 0:
                o = t['order']; sd = t['side']; R_px = o['limit'] * (o['stop_bps'] + self.cfg.exit_cost_bps) / 1e4
                t['peak'] = mark if t.get('peak') is None else (max(t['peak'], mark) if sd == 1 else min(t['peak'], mark))
                if sd * (t['peak'] - o['limit']) / R_px >= self.cfg.trail_be_R:
                    be = o['limit'] * (1 + sd * self.cfg.exit_cost_bps / 1e4); new = t['peak'] - sd * self.cfg.trail_R * R_px
                    new = max(new, be) if sd == 1 else min(new, be)
                    if sd * (new - t['stop']) >= 0.1 * R_px:                     # move only in steps >= 0.1R (fewer order replacements)
                        old = t['stop']; t['stop'] = new
                        if self._protect(abs(pos), now): self.log(dict(kind='trail', t=now, old_stop=old, new_stop=new, peak=t['peak']))
                        else: return None
        if t['phase'] == 'open':
            s = self.b.algo(t['stops'][-1]) if t['stops'] else dict(status='NOT_FOUND')
            if s['status'] in ('CANCELED', 'NOT_FOUND', 'EXPIRED', 'REJECTED'):
                self.log(dict(kind='warn', t=now, reason='stop_missing_replacing', status=s['status'])); t['stop_qty'] = 0.0; t['stops'] = []
                if not self._protect(abs(pos), now): return None
            if t['tp_cid'] is None: self._place_tp(now)
            if t['t_fill'] is not None and now - t['t_fill'] >= self.cfg.max_hold_min * 60:
                if t['tp_cid']: self.b.cancel(t['sym'], t['tp_cid'])
                self.b.market_close(t['sym'], t['side'], abs(pos), t['base'] + '-x'); t['phase'] = 'closing'; t['exit'] = 'time'
                self.log(dict(kind='time_exit', t=now))
        return None
    def _finish(self, now):
        t = self.t
        for cid, algo in [(c, True) for c in t['stops']] + ([(t['tp_cid'], False)] if t.get('tp_cid') else []):
            try: self.b.cancel(t['sym'], cid, algo)
            except Exception as e: self.log(dict(kind='error', t=now, err=repr(e)[:150]))
        if t['exit'] is None:
            tp = self.b.order(t['sym'], t['tp_cid'])['status'] if t.get('tp_cid') else None
            t['exit'] = 'tp' if tp == 'FILLED' else 'stop'
        inc = self.b.realized(t['sym'], int((t['t_fill'] or t['t_placed']) * 1000) - 5000)
        if inc['REALIZED_PNL'] == 0 and now - t.get('flat_since', now) < 60:          # income records can lag a few seconds
            t.setdefault('flat_since', now); return None
        o = t['order']; usdc = inc['REALIZED_PNL'] + inc['COMMISSION'] + inc['FUNDING_FEE']; notional = t['filled'] * (t.get('fill_px') or o['limit'])
        risk = o['risk_usdc'] * (t['filled'] / o['qty'] if o['qty'] else 1)
        res = dict(sym=t['sym'], side=t['side'], setup='S0', t_signal=o['t'], t_fill=t['t_fill'], t_exit=now, exit=t['exit'], net_bps=usdc / notional * 1e4 if notional else 0.0,
                   stop_bps=o['stop_bps'], R=usdc / risk if risk else 0.0, usdc=usdc, notional=notional, eligible=True, hold_min=int((now - (t['t_fill'] or now)) // 60),
                   fund_bps=-inc['FUNDING_FEE'] / notional * 1e4 if notional else 0.0, pnl_parts=inc)
        self.log(dict(kind='closed', t=now, **{k: v for k, v in res.items() if k != 'pnl_parts'}, pnl_parts=inc)); self.t = None
        return res

class LiveRunner(Shadow):
    """Signals from the shared Shadow pipeline; one LiveTrader per open symbol (max cfg.max_positions)."""
    def __init__(self, cfg, feed, broker, state_dir):
        super().__init__(cfg, feed, state_dir)
        self.broker = broker; self.quote = cfg.symbols[0][-4:]; self.traders = {}; self.halted = None; b = self.books['S0']; b.pos = None
        sf = self.S / 'live.json'
        if sf.exists():
            d = json.loads(sf.read_text()); self.halted = d.get('halted')
            if 'trade' in d: d = dict(trades={(d['trade'] or {}).get('sym', '_'): dict(trade=d['trade'], halted=d.get('halted'))} if d.get('trade') else {}, halted=d.get('halted'))
            for sym, td in d.get('trades', {}).items():
                tr = LiveTrader(broker, cfg, b.log); tr.load(td); self.traders[sym] = tr
        b.eng.slots = {}
        for sym, tr in self.traders.items():
            if tr.t: b.eng.occupy(sym)
    def tf_snapshot(self, sym):
        from .shadow import tf_view
        out = {}
        for iv in ('1m', '5m', '15m'):
            try: v = tf_view(self.feed.klines(sym, iv, 300)); out[iv] = {k: v.get(k) for k in ('ema_trend', 'structure', 'break_state', 'swing_high', 'swing_low')}
            except Exception as e: out[iv] = dict(status='data_missing')
        return out
    def hourly(self, hour):
        b = self.books['S0']
        if self.halted or (self.S / 'STOP').exists():
            b.log(dict(kind='reject', t=hour, sym='*', reason='halted:' + (self.halted or {}).get('reason', 'STOP file'))); b.eng.last_signal_t = max(b.eng.last_signal_t, hour); self.last_hour = hour; return
        try: b.eng.equity = self.broker.balance(self.quote)[0]
        except Exception as e: b.log(dict(kind='reject', t=hour, sym='*', reason='balance_unavailable')); self.event(kind='error', t=hour, err=repr(e)[:150]); return
        super().hourly(hour)
    def _open(self, b, o):
        now = self.feed.now()
        if not o.eligible: b.log(dict(kind='reject', t=o.t, sym=o.sym, reason='kill_switch_last50_mean_R<=0')); b.eng.release(o.sym); return
        b.log(dict(kind='analysis', t=o.t, sym=o.sym, side=o.side, tf=self.tf_snapshot(o.sym)))          # 1m/5m/15m structure at entry (information only)
        tr = self.traders.get(o.sym) or LiveTrader(self.broker, self.cfg, b.log); self.traders[o.sym] = tr
        if not tr.open(o, now): b.eng.release(o.sym)
    def manage(self, now):
        b = self.books['S0']
        for sym, tr in list(self.traders.items()):
            res = tr.poll(now)
            if res is not None: b.eng.on_result(res)
            if tr.halted and not self.halted: self.halted = tr.halted; b.log(dict(kind='halt', t=now, reason='global_after_' + tr.halted['reason']))
        if b.eng.halted and not self.halted: self.halted = dict(reason='loss_cap_net_-50', t=now)
    def save(self):
        super().save(); d = dict(halted=self.halted, trades={s: tr.dump() for s, tr in self.traders.items() if tr.t or tr.halted})
        tmp = self.S / 'live.tmp'; tmp.write_text(json.dumps(d, default=float)); tmp.replace(self.S / 'live.json')

def startup_checks(broker, cfg, state_dir, place=False):
    out = []; ok = True
    def chk(name, cond, info=''):
        nonlocal ok; ok &= bool(cond); out.append(('PASS ' if cond else 'FAIL ') + name + (' ' + info if info else ''))
    chk('API keys present', bool(broker._key and broker._secret))
    try: chk('server time sync', abs(broker.sync_time()) < 3000, f'offset {broker.offset_ms} ms')
    except Exception as e: chk('server time sync', False, repr(e)[:100])
    try: broker.load_filters(cfg.symbols); chk('symbols listed', True, ', '.join(f"{s} tick {f['tick']} step {f['step']}" for s, f in broker.filters.items()))
    except Exception as e: chk('symbols listed', False, repr(e)[:150])
    q = cfg.symbols[0][-4:]
    try: bal, av = broker.balance(q); chk(f'{q} balance readable', bal > 0, f'balance {bal:.2f} available {av:.2f}')
    except Exception as e: chk(f'{q} balance readable', False, repr(e)[:150])
    try: chk('one-way position mode', broker.one_way_mode())
    except Exception as e: chk('one-way position mode', False, repr(e)[:100])
    st = {}
    p = pathlib.Path(state_dir) / 'live.json'
    if p.exists(): st = json.loads(p.read_text())
    own = set((st.get('trades') or {}).keys()) | ({(st.get('trade') or {}).get('sym')} if st.get('trade') else set())
    try:
        pos = {s: v for s, v in broker.positions().items() if s in cfg.symbols}
        foreign = {k: v for k, v in pos.items() if k not in own}
        out.append(('WARN ' if foreign else 'PASS ') + 'manual/foreign positions ' + (str(foreign) + ' -> those symbols are skipped until flat' if foreign else 'none'))
        oo = [o for o in broker.open_orders() if o['sym'] in cfg.symbols and not o['cid'].startswith('sf25')]
        out.append(('WARN ' if oo else 'PASS ') + f'manual open orders on traded symbols: {len(oo)}' + (' -> those symbols are skipped' if oo else ''))
    except Exception as e: chk('positions/orders readable', False, repr(e)[:150])
    for s in cfg.symbols:
        try:
            cr = broker.commission(s); out.append(f'INFO {s} fee maker {cr[0]*100:.4f}% taker {cr[1]*100:.4f}%' if cr else f'INFO {s} fee unknown')
        except Exception: pass
    return ok, out

def order_test(broker, sym):
    """ONE post-only order 3 % away (cannot fill) + cancel; ONE algo stop far away + cancel. Proves signing/permissions/endpoints."""
    k = BinanceFeed(base=broker.base).klines(sym, '1m', 2); px = float(k.c.iloc[-1]); f = broker.filters[sym]
    qty = max(f['step'], f['step'] * ((f['min_notional'] * 1.2 / (px * 0.97)) // f['step'] + 1)); cid = f'sf25-test-{int(time.time())}'; res = []
    r = broker.entry(sym, 1, qty, px * 0.97, cid + '-e'); res.append(('post-only entry placed', r['ok'], r.get('code')))
    time.sleep(1); st = broker.order(sym, cid + '-e'); res.append(('entry visible as NEW', st['status'] == 'NEW', st['status']))
    c = broker.cancel(sym, cid + '-e'); time.sleep(1); st = broker.order(sym, cid + '-e'); res.append(('entry canceled', st['status'] == 'CANCELED', st['status']))
    r = broker.stop(sym, 1, qty, px * 0.5, cid + '-s1'); res.append(('algo STOP_MARKET placed', r['ok'], f"{r.get('code')} {r.get('msg') or ''}"[:80]))
    if r['ok']:
        time.sleep(1); a = broker.algo(cid + '-s1'); res.append(('algo stop visible', a['status'] == 'NEW', a['status']))
        broker.cancel(sym, cid + '-s1', True); time.sleep(1); a = broker.algo(cid + '-s1'); res.append(('algo stop canceled', a['status'] in ('CANCELED', 'NOT_FOUND'), a['status']))
    return res

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--state', default='./live_state'); ap.add_argument('--check', action='store_true'); ap.add_argument('--order-test', action='store_true')
    ap.add_argument('--live', action='store_true'); ap.add_argument('--testnet', action='store_true'); ap.add_argument('--symbols', default=''); ap.add_argument('--keys-file', default=None); ap.add_argument('--trail', action='store_true'); a = ap.parse_args()
    cfg = live_cfg([s for s in a.symbols.split(',') if s] or None, a.trail); key, sec = load_keys(a.keys_file)
    base = TESTNET if a.testnet else MAINNET; enabled = a.live or a.order_test
    broker = Broker(key, sec, base, enabled=enabled); pathlib.Path(a.state).mkdir(parents=True, exist_ok=True)
    print('endpoint:', base, '| symbols:', ','.join(cfg.symbols), '| S0 | max loss/trade', cfg.risk_usdc, '| net loss cap', cfg.loss_cap, '| positions', cfg.max_positions, '| TP', cfg.tp_R, 'R | trail', bool(cfg.trail_be_R))
    ok, lines = startup_checks(broker, cfg, a.state); print('\n'.join(lines)); print('CHECK', 'OK' if ok else 'FAILED')
    if a.check: sys.exit(0 if ok else 1)
    if not ok: sys.exit('refusing to continue: startup checks failed')
    if not broker.live_ok(): sys.exit('real orders disabled: set SMARTFIVE25_LIVE=I_UNDERSTAND_REAL_MONEY_IS_AT_RISK')
    if a.order_test:
        r = order_test(broker, cfg.symbols[1] if len(cfg.symbols) > 1 else cfg.symbols[0])
        for n, good, info in r: print(('PASS ' if good else 'FAIL ') + n, info)
        sys.exit(0 if all(g for _, g, _ in r) else 1)
    lev = {}
    for s in cfg.symbols:
        try: lev[s] = broker.set_leverage(s, cfg.leverage)
        except Exception as e: print('WARN', s, repr(e)[:200]); lev[s] = None
    print('leverage:', lev)
    bad = [s for s, v in lev.items() if not v]
    if bad: cfg.symbols = tuple(s for s in cfg.symbols if s not in bad); print('WARN symbols disabled (leverage not confirmed):', bad)
    if not cfg.symbols: sys.exit('no tradable symbol left')
    feed = BinanceFeed(base=base); feed.sync_time(); run = LiveRunner(cfg, feed, broker, a.state); last = 0
    run.event(kind='live_start', base=base, symbols=list(cfg.symbols), leverage=lev)
    while True:
        try:
            if time.time() - last > 3600: feed.sync_time(); broker.sync_time(); last = time.time()
            run.step(feed.now())
        except Exception as e: run.event(kind='error', t=int(time.time()), err=repr(e)[:200])
        time.sleep(5)

if __name__ == '__main__': main()
