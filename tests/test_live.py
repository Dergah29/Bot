"""LIVE order-lifecycle tests against an in-memory fake exchange (no network). Every test checks concrete exchange-side effects."""
import sys, json, pathlib, hmac, hashlib, urllib.parse; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pytest, requests
from smartfive25.engine import Order
from smartfive25.live import LiveTrader, live_cfg
from smartfive25 import broker as BR

class FakeEx:
    def __init__(self): self.orders = {}; self.algos = {}; self.pos = {}; self.calls = []; self.income = dict(REALIZED_PNL=0.0, COMMISSION=0.0, FUNDING_FEE=0.0); self.reject_stop = False; self.down = False; self.mark = {}; self.manual_orders = []
    def _c(self, *a):
        self.calls.append(a)
        if self.down: raise RuntimeError('network down')
    def entry(self, sym, side, qty, price, cid): self._c('entry', cid); self.orders[cid] = dict(status='NEW', executed=0.0, avg=price, sym=sym, side=side, qty=qty); return dict(ok=True, qty=qty, price=price)
    def stop(self, sym, side, qty, trig, cid):
        self._c('stop', cid, qty)
        if self.reject_stop: return dict(ok=False, code=-2021, msg='would trigger')
        self.algos[cid] = dict(status='NEW', qty=qty); return dict(ok=True, trigger=trig)
    def tp(self, sym, side, qty, price, cid): self._c('tp', cid, qty); self.orders[cid] = dict(status='NEW', executed=0.0, avg=price, sym=sym); return dict(ok=True, price=price)
    def cancel(self, sym, cid, algo=False):
        self._c('cancel', cid)
        d = self.algos if algo else self.orders
        if cid in d and d[cid]['status'] in ('NEW', 'PARTIALLY_FILLED'): d[cid]['status'] = 'CANCELED'
        return dict(ok=True)
    def order(self, sym, cid): self._c('order', cid); o = self.orders.get(cid); return dict(status='NOT_FOUND', executed=0.0, avg=0.0) if o is None else dict(status=o['status'], executed=o['executed'], avg=o['avg'])
    def algo(self, cid): self._c('algo', cid); a = self.algos.get(cid); return dict(status='NOT_FOUND') if a is None else dict(status=a['status'])
    def positions(self): self._c('positions'); return {s: dict(qty=q, entry=0, mark=self.mark.get(s, 0.0)) for s, q in self.pos.items() if q}
    def market_close(self, sym, side, qty, cid): self._c('market', cid, qty); self.pos[sym] = 0.0; return dict(ok=True)
    def realized(self, sym, since): self._c('income'); return dict(self.income)
    def open_orders(self, sym=None): self._c('open_orders'); return [dict(cid=c, sym=o['sym'], algo=False) for c, o in self.orders.items() if o['status'] in ('NEW', 'PARTIALLY_FILLED') and (sym is None or o['sym'] == sym)] + list(self.manual_orders)
    # test helpers
    def fill(self, cid, q, sym='ETHUSDC', side=1):
        o = self.orders[cid]; o['executed'] = q; o['status'] = 'FILLED' if q >= o['qty'] - 1e-12 else 'PARTIALLY_FILLED'; self.pos[sym] = side * q

def mk(side=1):
    return Order('ETHUSDC', side, 3600, 2000.0, 2000.0 - side * 30, 2000.0 + side * 46.8, 370.0, 2.5, 150.0, 'S0', True, 0.185)
@pytest.fixture()
def env():
    ex = FakeEx(); logs = []; tr = LiveTrader(ex, live_cfg(), logs.append); return ex, tr, logs
def kinds(logs): return [l['kind'] for l in logs]

def test_full_tp_path_stop_before_tp_and_real_pnl(env):
    ex, tr, logs = env; assert tr.open(mk(), 0)
    e = tr.t['entry_cid']; ex.fill(e, 0.185); tr.poll(10)
    i_stop = next(i for i, c in enumerate(ex.calls) if c[0] == 'stop'); i_tp = next(i for i, c in enumerate(ex.calls) if c[0] == 'tp'); assert i_stop < i_tp      # protected BEFORE anything else
    assert ex.algos[tr.t['stops'][0]]['qty'] == pytest.approx(0.185)
    ex.orders[tr.t['tp_cid']].update(status='FILLED', executed=0.185); ex.pos['ETHUSDC'] = 0; ex.income = dict(REALIZED_PNL=8.66, COMMISSION=0.0, FUNDING_FEE=-0.1)
    res = tr.poll(20)
    assert res['exit'] == 'tp' and res['usdc'] == pytest.approx(8.56) and res['R'] == pytest.approx(8.56 / 2.5) and tr.t is None
    assert all(a['status'] == 'CANCELED' for a in ex.algos.values())                       # leftover stop removed
def test_partial_fill_grows_stop_replace_then_cancel_and_ttl(env):
    ex, tr, logs = env; tr.open(mk(), 0); e = tr.t['entry_cid']
    ex.fill(e, 0.08); tr.poll(10); s1 = tr.t['stops'][0]; assert ex.algos[s1]['qty'] == pytest.approx(0.08)
    ex.fill(e, 0.12); tr.poll(20); s2 = tr.t['stops'][0]; assert s2 != s1 and ex.algos[s2]['qty'] == pytest.approx(0.12) and ex.algos[s1]['status'] == 'CANCELED'
    seq = [(c[0], c[1]) for c in ex.calls if c[0] in ('stop', 'cancel')]; assert seq.index(('stop', s2)) < seq.index(('cancel', s1))   # new stop placed before old canceled
    tr.poll(181); assert ex.orders[e]['status'] == 'CANCELED'                               # TTL 3 min -> rest of entry canceled
    tr.poll(185); assert tr.t['phase'] == 'open' and [c for c in ex.calls if c[0] == 'tp'][-1][2] == pytest.approx(0.12)
def test_unfilled_entry_returns_no_fill(env):
    ex, tr, logs = env; tr.open(mk(), 0); tr.poll(181); r = tr.poll(185); assert r['exit'] == 'unfilled' and tr.t is None and 'stop' not in [c[0] for c in ex.calls]
def test_stop_rejected_triggers_emergency_close_and_halt(env):
    ex, tr, logs = env; ex.reject_stop = True; tr.open(mk(), 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10)
    assert ('market', tr.t['base'] + '-x', 0.185) in ex.calls and tr.halted and tr.halted['reason'] == 'stop_not_placed'
    assert not tr.open(mk(), 100) and logs[-1]['reason'] == 'technical_halt'
def test_vanished_stop_is_replaced(env):
    ex, tr, logs = env; tr.open(mk(), 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10); s1 = tr.t['stops'][0]
    ex.algos[s1]['status'] = 'CANCELED'; tr.poll(20); assert tr.t['stops'][0] != s1 and ex.algos[tr.t['stops'][0]]['status'] == 'NEW'
def test_exchange_unreachable_90s_flattens(env):
    ex, tr, logs = env; tr.open(mk(), 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10); ex.down = True
    tr.poll(20); tr.poll(80); assert not tr.halted
    ex.down = False; orig = ex.positions; ex.positions = lambda: (_ for _ in ()).throw(RuntimeError('positions unavailable'))
    tr.poll(100); tr.poll(200); assert tr.halted and 'unknown' in tr.halted['reason']
def test_time_exit_after_24h(env):
    ex, tr, logs = env; tr.open(mk(), 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10)
    tr.poll(10 + 24 * 3600); assert tr.t['exit'] == 'time' and ('market', tr.t['base'] + '-x', 0.185) in ex.calls and ex.orders[tr.t['tp_cid']]['status'] == 'CANCELED'
def test_restart_mid_trade_continues(env):
    ex, tr, logs = env; tr.open(mk(), 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10)
    tr2 = LiveTrader(ex, live_cfg(), logs.append); tr2.load(json.loads(json.dumps(tr.dump()))); assert tr2.t['phase'] == 'open'
    ex.algos[tr2.t['stops'][0]]['status'] = 'TRIGGERED'; ex.pos['ETHUSDC'] = 0; ex.income = dict(REALIZED_PNL=-2.4, COMMISSION=-0.11, FUNDING_FEE=0.0)
    r = tr2.poll(50); assert r['exit'] == 'stop' and r['usdc'] == pytest.approx(-2.51) and r['R'] == pytest.approx(-2.51 / 2.5)
def test_short_side_mirror(env):
    ex, tr, logs = env; tr.open(mk(-1), 0); ex.fill(tr.t['entry_cid'], 0.185, side=-1); tr.poll(10); assert tr.t['phase'] == 'open' and ex.pos['ETHUSDC'] == -0.185

# ---------------- broker: gate, signing, no blind retries ----------------
def test_broker_refuses_mutations_without_env_token(monkeypatch):
    monkeypatch.delenv('SMARTFIVE25_LIVE', raising=False); b = BR.Broker('k', 's', enabled=True); b.filters['ETHUSDC'] = dict(step=.001, mstep=.001, tick=.01, min_notional=20)
    sent = []; monkeypatch.setattr(b.s, 'request', lambda *a, **k: sent.append(a))
    with pytest.raises(BR.LiveDisabled): b.entry('ETHUSDC', 1, 0.1, 2000.0, 'sf25-x-e')
    assert sent == []
def test_signature_and_single_try_on_mutation(monkeypatch):
    monkeypatch.setenv('SMARTFIVE25_LIVE', BR.LIVE_TOKEN); b = BR.Broker('KEY', 'SECRET', enabled=True); b.filters['ETHUSDC'] = dict(step=.001, mstep=.001, tick=.01, min_notional=20); urls = []
    def boom(method, url, headers=None, timeout=None): urls.append((method, url, headers)); raise requests.ConnectionError('reset')
    monkeypatch.setattr(b.s, 'request', boom)
    with pytest.raises(BR.Uncertain): b.entry('ETHUSDC', 1, 0.1234, 2000.017, 'sf25-x-e')
    assert len(urls) == 1                                                                   # never replayed
    m, url, h = urls[0]; qs = url.split('?', 1)[1]; body, sig = qs.rsplit('&signature=', 1)
    assert sig == hmac.new(b'SECRET', body.encode(), hashlib.sha256).hexdigest() and h['X-MBX-APIKEY'] == 'KEY'
    q = dict(urllib.parse.parse_qsl(body)); assert q['timeInForce'] == 'GTX' and q['quantity'] == '0.123' and q['price'] == '2000.01'   # lot/tick rounding, maker-friendly price
def test_algo_stop_params(monkeypatch):
    monkeypatch.setenv('SMARTFIVE25_LIVE', BR.LIVE_TOKEN); b = BR.Broker('K', 'S', enabled=True); b.filters['ETHUSDC'] = dict(step=.001, mstep=.001, tick=.01, min_notional=20); got = []
    class R: status_code = 200; headers = {}; json = staticmethod(lambda: dict(algoStatus='NEW'))
    monkeypatch.setattr(b.s, 'request', lambda m, url, headers=None, timeout=None: got.append((m, url)) or R())
    b.stop('ETHUSDC', -1, 0.185, 2030.004, 'sf25-ETH-1-s1'); m, url = got[0]; q = dict(urllib.parse.parse_qsl(url.split('?', 1)[1]))
    assert url.split('?')[0].endswith('/fapi/v1/algoOrder') and q['algoType'] == 'CONDITIONAL' and q['type'] == 'STOP_MARKET' and q['side'] == 'BUY' and q['reduceOnly'] == 'true' and q['triggerPrice'] == '2030.01'
def test_keys_loaded_from_old_config_and_never_in_repr(tmp_path, monkeypatch):
    monkeypatch.delenv('BINANCE_API_KEY', raising=False); monkeypatch.delenv('BINANCE_API_SECRET', raising=False)
    p = tmp_path / 'c.json'; p.write_text(json.dumps(dict(exchange=dict(key='AAA', secret='BBB')))); k, s = BR.load_keys(str(p)); assert (k, s) == ('AAA', 'BBB')
    assert 'AAA' not in repr(BR.Broker(k, s)) and 'BBB' not in repr(BR.Broker(k, s))

def test_live_runner_two_positions_10usdc_risk_analysis_and_STOP(tmp_path, monkeypatch):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent)); import test_v25 as T
    import pandas as pd; from smartfive25 import shadow as SH; from smartfive25.live import LiveRunner
    m1, met, fund = T.synth(); syms = ('ETHUSDC', 'SOLUSDC', 'XRPUSDC'); feed = T.FakeFeed(m1, syms); hour0 = int(m1.t.iloc[0]) + 3600 * 1100; feed.now_s = hour0 + 20
    for sy in syms: feed.f[sy] = feed.f['ETHUSDC'] if 'ETHUSDC' in feed.f else []
    def fake_core(g, g5, m1_, oi_t, oi_v, f_t, f_v, sym, cfg_, which, rng=None, warmup=0):
        last = g.iloc[-1]; px = float(last.c); return pd.DataFrame([dict(avail=int(last.avail), sym=sym, side=1, close=px, atr=px * 0.01, vol_ratio=1.0, stop=float('nan'), score=1.0, setup='S0')])
    monkeypatch.setattr(SH, 'core', fake_core)
    ex = FakeEx(); ex.balance = lambda q: (195.0, 195.0); cfg = live_cfg(list(syms)); run = LiveRunner(cfg, feed, ex, tmp_path)
    cfg.qty_step.update(SOL=0.001, XRP=0.001); cfg.min_notional.update(SOL=5.0, XRP=5.0); run.step(feed.now_s)
    e = [c for c in ex.calls if c[0] == 'entry']; assert len(e) == 2                                      # 3 signals, max 2 positions
    for tr in run.traders.values():
        if tr.t: o = tr.t['order']; assert 9.0 <= o['risk_usdc'] <= 10.0 + 1e-9   # lot rounding only ever lowers risk and o['notional'] / 125 <= 50
    J = T.jl(tmp_path / 'journal_S0.jsonl'); an = [r for r in J if r['kind'] == 'analysis']; assert len(an) == 2 and set(an[0]['tf']) == {'1m', '5m', '15m'}
    rej = [r.get('reason') for r in J if r['kind'] == 'reject']; assert 'position_open' in rej, rej
    for tr in run.traders.values(): tr.t = None
    run.books['S0'].eng.slots = {}; (tmp_path / 'STOP').write_text('1'); feed.now_s += 3600; run.step(feed.now_s)
    assert len([c for c in ex.calls if c[0] == 'entry']) == 2 and any('STOP file' in r.get('reason', '') for r in T.jl(tmp_path / 'journal_S0.jsonl'))
def test_live_trailing_moves_stop_up_via_replace(env):
    ex, _, logs = env; tr = LiveTrader(ex, live_cfg(trail=True), logs.append); o = mk(); tr.open(o, 0); ex.fill(tr.t['entry_cid'], 0.185); tr.poll(10)
    R_px = 2000 * (150 + 6) / 1e4; s1 = tr.t['stops'][0]
    ex.mark['ETHUSDC'] = 2000 + 0.5 * R_px; tr.poll(20); assert tr.t['stops'][0] == s1                    # +0.5R: nothing moves
    ex.mark['ETHUSDC'] = 2000 + 1.0 * R_px; tr.poll(30); assert tr.t['stop'] == pytest.approx(2000 * 1.0006) and ex.algos[s1]['status'] == 'CANCELED'   # breakeven
    ex.mark['ETHUSDC'] = 2000 + 2.5 * R_px; tr.poll(40); assert tr.t['stop'] == pytest.approx(2000 + 1.5 * R_px)        # trails 1R behind the peak
    ex.mark['ETHUSDC'] = 2000 + 1.8 * R_px; tr.poll(50); assert tr.t['stop'] == pytest.approx(2000 + 1.5 * R_px)        # never moves back
    assert any(l['kind'] == 'trail' for l in logs)
def test_net_loss_cap_50_halts_runner_logic():
    from smartfive25.engine import Engine
    e = Engine(live_cfg())
    for i, u in enumerate([-10, -10, +6, -10, -10, -10, -10]):
        e.on_result(dict(sym='ETHUSDC', side=1, setup='S0', t_signal=3600 * i, t_fill=0, t_exit=3600 * i + 60, exit='x', net_bps=0, stop_bps=150, R=u / 10, usdc=float(u), notional=640, eligible=True, hold_min=1, fund_bps=0))
        if i < 6: assert not e.halted
    assert e.halted and e.net_pnl == -54 and e.gross_loss == 60                                           # NET -54 <= -50 -> permanent stop

def test_manual_position_or_order_blocks_entry(env):
    ex, tr, logs = env; ex.pos['ETHUSDC'] = 0.5                                                   # user's own manual position
    assert not tr.open(mk(), 0) and logs[-1]['reason'] == 'foreign_position_or_order' and not [c for c in ex.calls if c[0] == 'entry']
    ex.pos['ETHUSDC'] = 0; ex.manual_orders = [dict(cid='web_123', sym='ETHUSDC', algo=False)]      # user's own open order
    assert not tr.open(mk(), 10) and logs[-1]['reason'] == 'foreign_position_or_order'
    ex.manual_orders = []; assert tr.open(mk(), 20)
