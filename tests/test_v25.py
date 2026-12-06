"""V25 tests. Each test asserts a concrete behaviour (numbers, states, journal reasons), not just that code runs."""
import sys, json, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd, pytest
from smartfive25.config import Cfg
from smartfive25.engine import Engine, Position, Order, liq_distance, position_dump, position_load
from smartfive25.strategies import generate, core, bars, known_swings
from smartfive25 import shadow as SH
from smartfive25.shadow import Shadow, h1_frame, m5_frame

C = Cfg()
def order(side=1, t=0, sym='BTCUSDC'): return Order(sym, side, t, 100.0, 100.0 - side * 1.0, 100.0 + side * 1.59, 446.0, 5.0, 100.0)
def opened(side=1, funding=None):
    p = Position(order(side), C, funding); p.on_minute(0, 100.0, 100.05 if side == -1 else 100.02, 99.9 if side == 1 else 99.98, 100.0)
    if side == -1: p.on_minute(0, 100.0, 100.05, 99.95, 100.0) if p.state == 'pending' else None
    return p

# ---------------- costs, funding, exits ----------------
def test_commission_and_slippage_on_stop_exit():
    p = opened(); r = p.on_minute(60, 100, 100.2, 98.99, 99.5)
    assert r['exit'] == 'stop' and r['net_bps'] == pytest.approx(-(100 + 4 + 2)) and r['R'] == pytest.approx(-1.0)
    assert r['usdc'] == pytest.approx(-106e-4 * 446.0)
def test_tp_is_maker_zero_fee_and_time_exit_pays_taker_plus_slip():
    p = opened(); r = p.on_minute(60, 100, 101.6, 99.5, 101.0); assert r['exit'] == 'tp' and r['net_bps'] == pytest.approx(159.0)
    q = Position(order(), Cfg(max_hold_min=2)); q.on_minute(0, 100, 100.02, 99.9, 100); q.on_minute(60, 100, 100.3, 99.8, 100.2)
    r2 = q.on_minute(120, 100.2, 100.4, 99.9, 100.3); assert r2['exit'] == 'time' and r2['net_bps'] == pytest.approx(30 - 6)
def test_funding_long_pays_short_receives_and_charged_on_fill_minute():
    fl = Position(order(1), C, {0: 0.0001, 120: 0.0001}); fl.on_minute(0, 100, 100.02, 99.9, 100); fl.on_minute(60, 100, 100.3, 99.8, 100.1)
    r = fl.on_minute(120, 100, 101.6, 99.9, 101); assert r['fund_bps'] == pytest.approx(2.0) and r['net_bps'] == pytest.approx(159 - 2)
    fs = Position(order(-1), C, {60: 0.0003}); fs.on_minute(0, 100, 100.02, 99.98, 100); assert fs.state == 'open'
    fs.on_minute(60, 100, 100.3, 99.8, 100.1); r = fs.on_minute(120, 100, 100.1, 98.3, 98.5); assert r['fund_bps'] == pytest.approx(-3.0) and r['net_bps'] == pytest.approx(159 + 3)
def test_stop_checked_before_time_exit_on_last_minute():
    q = Position(order(), Cfg(max_hold_min=2)); q.on_minute(0, 100, 100.02, 99.9, 100); q.on_minute(60, 100, 100.3, 99.8, 100.2)
    r = q.on_minute(120, 100.2, 100.4, 98.5, 100.3); assert r['exit'] == 'stop'
def test_gap_through_stop_fills_at_open_worse_than_1R():
    p = opened(); r = p.on_minute(60, 98.0, 98.5, 97.5, 98.2); assert r['exit'] == 'stop_gap' and r['net_bps'] == pytest.approx(-200 - 6)
def test_missed_limit_and_cancel_if_stop_touched_before_fill():
    p = Position(order(), C)
    for t in (0, 60): assert p.on_minute(t, 100.3, 100.5, 100.0, 100.4) is None          # touching the limit is NOT a fill
    assert p.on_minute(120, 100.3, 100.5, 100.01, 100.4)['exit'] == 'unfilled'
    q = Position(order(), C); assert q.on_minute(0, 100.3, 100.5, 98.9, 99.0)['exit'] == 'canceled_stop_touched'
def test_position_serialisation_roundtrip_keeps_funding_and_state():
    p = opened(funding={}); p.fund_bps = 1.5; p.held = 7; q = position_load(json.loads(json.dumps(position_dump(p))), C)
    assert (q.state, q.held, q.fund_bps, q.o.stop) == ('open', 7, 1.5, p.o.stop)

# ---------------- sizing, margin, liquidation, config ----------------
def test_risk_1pct_and_hard_margin_cap():
    o, why = Engine(C).plan('ETHUSDC', 1, 0, 100.0, 1.0, 1.0); assert why == 'ok' and o.risk_usdc == pytest.approx(5.0, rel=2e-3)
    o2, _ = Engine(Cfg(equity=1e5, stop_min=0.0001, liq_buffer=0)).plan('ETHUSDC', 1, 0, 100.0, 0.25, 1.0); assert o2.notional <= 6250 + 1e-9
def test_liquidation_distance_formula_and_reject():
    assert liq_distance(500, 400, 0.004) == pytest.approx((500 - 1.6) / 400)
    # with 1 % risk sizing the liquidation move is ~ stop / risk_pct = 100 x the stop distance -> always far
    e = Engine(C)
    for atr in (0.25, 0.5, 1.0, 1.5, 2.0):
        o, why = e.plan('ETHUSDC', 1, 0, 100.0, atr, 1.0); assert why == 'ok' and liq_distance(e.equity, o.notional, C.mmr) > 40 * o.stop_bps / 1e4
    # the guard itself fires when maintenance margin would eat the account (forced via an extreme mmr)
    assert Engine(Cfg(mmr=1.6)).plan('ETHUSDC', 1, 0, 100.0, 1.0, 1.0)[1] == 'liquidation_too_close'
def test_lot_rounding_never_increases_risk():
    o, _ = Engine(C).plan('BTCUSDC', 1, 0, 100000.0, 1000.0, 1.0); assert o.notional == pytest.approx(300.0) and o.risk_usdc <= 5.0
def test_config_validation_blocks_unsafe_values():
    for bad in (dict(live_enabled=True), dict(risk_pct=0.05), dict(max_margin=60.0), dict(strategies=('S9',))):
        with pytest.raises(AssertionError): Cfg(**bad)

# ---------------- risk controls & duplicates ----------------
def cand(**k): return dict(dict(sym='ETHUSDC', side=1, close=100.0, atr=1.0, vol_ratio=1.0, score=3.0, stop=float('nan'), setup='S0'), **k)
def res(R, t, t_exit): return dict(sym='ETHUSDC', side=1, setup='S0', t_signal=t, t_fill=t, t_exit=t_exit, exit='x', net_bps=R * 156, stop_bps=150.0, R=R, usdc=R * 5, notional=320.0, eligible=True, hold_min=1, fund_bps=0.0)
def test_duplicate_signal_time_rejected():
    e = Engine(C); assert e.on_candidates(3600, [cand()]) is not None; e.on_result(dict(sym='ETHUSDC', exit='unfilled', t_signal=3600))
    assert e.on_candidates(3600, [cand()]) is None and e.rejects['already_processed'] == 1
def test_day_week_and_permanent_loss_cap():
    e = Engine(Cfg(max_trades_day=9))
    for i in range(2): e.on_candidates(3600 * (i + 1), [cand()]); e.on_result(res(-1.0, 3600 * (i + 1), 3600 * (i + 1) + 60))
    assert e.on_candidates(3600 * 5, [cand()]) is None and 'day_stop_-2R' in e.rejects
    f = Engine(Cfg(day_stop_R=-99, week_stop_R=-99, max_trades_day=99))
    for i in range(20): f.on_candidates(3600 * (i + 1), [cand()]); f.on_result(res(-1.0, 3600 * (i + 1), 3600 * (i + 1) + 60))
    assert f.halted and f.on_candidates(86400 * 60, [cand()]) is None and 'loss_cap_halt' in f.rejects

# ---------------- look-ahead / causality ----------------
def synth(n_min=60 * 1300, seed=0):
    r = np.random.default_rng(seed); k = np.arange(n_min)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.0009, n_min) + 0.0004 * np.sin(k / 3000)) + 0.012 * np.sin(2 * np.pi * k / 1200))   # trend + 20 h range cycle -> equal highs/lows, sweeps
    o = np.r_[c[0], c[:-1]]; h = np.maximum(o, c) * (1 + r.uniform(0, 6e-4, n_min)); l = np.minimum(o, c) * (1 - r.uniform(0, 6e-4, n_min)); v = r.uniform(1, 3, n_min) * np.repeat(np.exp(r.normal(0, .6, n_min // 60 + 1)), 60)[:n_min]   # hourly volume regimes
    m1 = pd.DataFrame(dict(t=60 * np.arange(n_min) + 1_700_000_000 // 3600 * 3600, o=o, h=h, l=l, c=c, v=v, tb=v * np.clip(r.normal(.5, .1, n_min), .01, .99)))
    oi_t = m1.t.to_numpy()[::5] + 300; oi_v = 1e4 * np.exp(np.cumsum(r.normal(0, 0.004, len(oi_t))))
    met = pd.DataFrame(dict(create_time=pd.to_datetime(oi_t - 300, unit='s'), sum_open_interest=oi_v))
    ft = m1.t.to_numpy()[::480]; fund = pd.DataFrame(dict(calc_time=ft * 1000, last_funding_rate=r.normal(1e-4, 1e-4, len(ft))))
    return m1, met, fund
@pytest.fixture(scope='module')
def data(): return synth()
@pytest.mark.parametrize('s', ['S0', 'S4', 'S5', 'S6', 'S7', 'Q1', 'G1', 'D1'])
def test_no_lookahead_prefix_invariance_every_strategy(data, s):
    """Candidates decided at or before time T must be identical whether or not data after T exists."""
    m1, met, fund = data; cut = m1.t.iloc[0] + 3600 * 1100
    cz = Cfg(z_thr=0.8)          # lower threshold only to get enough events; causality does not depend on it
    full = generate(m1, met, fund, 'ETHUSDC', cz, s); part = generate(m1[m1.t < cut], met, fund[fund.calc_time // 1000 < cut], 'ETHUSDC', cz, s)
    f = full[full.avail <= cut].reset_index(drop=True); p = part[part.avail <= cut].reset_index(drop=True)
    assert len(f) > 0, f'{s}: no candidates before the cut - test would be vacuous'
    cols = ['avail', 'side', 'close', 'stop']; pd.testing.assert_frame_equal(f[cols], p[cols], check_dtype=False)
@pytest.mark.parametrize('s', ['S1', 'S2'])
def test_structure_rules_causal_on_hourly_random_walk(s):
    r = np.random.default_rng(4); n = 5000; c = 100 * np.exp(np.cumsum(r.normal(0, .006, n))); o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + r.uniform(0, .003, n)); l = np.minimum(o, c) * (1 - r.uniform(0, .003, n))
    g = pd.DataFrame(dict(bt=3600 * np.arange(n), o=o, h=h, l=l, c=c, v=1.0, tb=.5, avail=3600 * (np.arange(n) + 1))); E = (np.array([], np.int64), np.array([]))
    full = core(g, None, None, E[0], E[1], E[0], E[1], 'ETHUSDC', C, s); cut = 3600 * 4000
    part = core(g[g.avail <= cut].reset_index(drop=True), None, None, E[0], E[1], E[0], E[1], 'ETHUSDC', C, s)
    f = full[full.avail <= cut]; assert len(f) > 20 and set(f.side) == {1, -1}
    pd.testing.assert_frame_equal(f[['avail', 'side', 'stop']].reset_index(drop=True), part[['avail', 'side', 'stop']].reset_index(drop=True), check_dtype=False)
def test_S3_equal_lows_sweep_fires_and_is_causal():
    """deterministic hourly range with equal lows + periodic sweep bars; prefix invariance + non-empty."""
    n = 900; k = np.arange(n); base = 100 + 1.0 * np.sin(2 * np.pi * k / 20)
    o = base.copy(); c = base + 0.05 * np.cos(2 * np.pi * k / 20); h = np.maximum(o, c) + 0.1; l = np.minimum(o, c) - 0.1
    for j in range(600 + 15, n, 60):                                     # sweep bar at a trough: wick below the equal lows, close back above, bullish
        l[j] = l[j - 20] - 0.2; o[j] = base[j] - 0.05; c[j] = base[j] + 0.3; h[j] = max(h[j], c[j] + 0.05)
    g = pd.DataFrame(dict(bt=3600 * k, o=o, h=h, l=l, c=c, v=1.0, tb=0.5, avail=3600 * (k + 1)))
    E = (np.array([], np.int64), np.array([]), np.array([], np.int64), np.array([]))
    full = core(g, None, None, E[0], E[1], E[2], E[3], 'ETHUSDC', C, 'S3'); cut = 3600 * 800
    part = core(g[g.avail <= cut].reset_index(drop=True), None, None, E[0], E[1], E[2], E[3], 'ETHUSDC', C, 'S3')
    assert (full.avail <= cut).sum() > 0 and (full.side == 1).any()
    pd.testing.assert_frame_equal(full[full.avail <= cut][['avail', 'side', 'stop']].reset_index(drop=True), part[['avail', 'side', 'stop']].reset_index(drop=True), check_dtype=False)
def test_swings_known_only_R_bars_later():
    h = np.array([1, 2, 3, 9, 3, 2, 1, 1, 1.]); l = h - 0.5; H1, _, _, _ = known_swings(h, l, 3, 3)
    assert np.isnan(H1[5]) and H1[6] == 9.0
def test_live_window_parity_with_full_history(data):
    """shadow sees only the last 1000 hourly bars; for each of the last 150 hours its decision must equal the full-history research decision."""
    m1, met, fund = data; g = bars(m1, 60); cz = Cfg(z_thr=0.8); hits = 0
    oi_t = ((pd.to_datetime(met.create_time) - pd.Timestamp('1970-01-01')) // pd.Timedelta('1s')).to_numpy().astype(np.int64) + 300; oi_v = met.sum_open_interest.to_numpy(float)
    ft, fv = fund.calc_time.to_numpy() // 1000, fund.last_funding_rate.to_numpy(float)
    for s in ('S0', 'S1', 'S2', 'S4', 'S5', 'S7', 'D1'):
        full = generate(m1, met, fund, 'ETHUSDC', cz, s)
        for i in range(len(g) - 150, len(g)):
            w = g.iloc[i - 999:i + 1].reset_index(drop=True); t = int(w.avail.iloc[-1])
            live = core(w, None, None, oi_t[oi_t <= t], oi_v[oi_t <= t], ft[ft <= t], fv[ft <= t], 'ETHUSDC', cz, s)
            a_ = full[full.avail == t][['side', 'stop']].to_numpy(float); b_ = live[live.avail == t][['side', 'stop']].to_numpy(float)
            np.testing.assert_allclose(a_, b_, rtol=1e-6, err_msg=f'{s} at hour {i}'); hits += len(a_)
    assert hits >= 10, 'parity test would be vacuous'
def test_missing_oi_gives_no_candidate_never_zero(data):
    m1, met, fund = data; g = bars(m1, 60)
    out = core(g, None, None, np.array([], np.int64), np.array([]), np.array([], np.int64), np.array([]), 'ETHUSDC', C, 'S0'); assert len(out) == 0
    assert len(core(g, None, None, np.array([], np.int64), np.array([]), np.array([], np.int64), np.array([]), 'ETHUSDC', C, 'S5')) == 0

# ---------------- shadow pipeline with a fake exchange ----------------
class FakeFeed:
    def __init__(self, m1, syms=('ETHUSDC',)):
        self.m1 = {s: m1 for s in syms}; self.now_s = 0; self.fail = False; self.fund_delay = 0
        self.f = {s: [(int(t), 1e-4) for t in m1.t.to_numpy()[::480]] for s in syms}
    def now(self): return self.now_s
    def _chk(self):
        if self.fail: raise SH.FeedError('network down')
    def klines(self, sym, interval, limit=500, start=None):
        self._chk(); m = self.m1[sym]; mins = {'1m': 1, '5m': 5, '15m': 15, '1h': 60}[interval]
        g = m[m.t + 60 <= self.now_s] if mins == 1 else bars(m[m.t + 60 <= self.now_s], mins)[['bt', 'o', 'h', 'l', 'c', 'v', 'tb']].rename(columns={'bt': 't'})
        if mins > 1: g = g[g.t + 60 * mins <= self.now_s]
        if start is not None: g = g[g.t >= start]; return g.iloc[:limit].reset_index(drop=True)
        return g.iloc[-limit:].reset_index(drop=True)
    def oi_hist(self, sym, start_s): self._chk(); return [(int(t), 1.0) for t in range(int(start_s) // 300 * 300 + 300, int(self.now_s) + 1, 300)][-8000:]
    def funding_hist(self, sym, limit=100): self._chk(); return [x for x in self.f[sym] if x[0] <= self.now_s - self.fund_delay][-limit:]
    def symbols(self):
        self._chk(); return {'ETHUSDC': dict(filters=[dict(filterType='LOT_SIZE', stepSize='0.001'), dict(filterType='MARKET_LOT_SIZE', stepSize='0.001'), dict(filterType='MIN_NOTIONAL', notional='20')])}
    def premium(self, sym):
        self._chk(); nxt = [x[0] for x in self.f[sym] if x[0] > self.now_s]; return 1e-4, (nxt[0] if nxt else self.now_s + 28800)
@pytest.fixture()
def fake(data, monkeypatch, tmp_path):
    m1 = data[0]; feed = FakeFeed(m1); cfg = Cfg(symbols=('ETHUSDC',), strategies=('S0', 'S5'))
    hour0 = int(m1.t.iloc[0]) + 3600 * 1100
    def fake_core(g, g5, m1_, oi_t, oi_v, f_t, f_v, sym, cfg_, which, rng=None, warmup=0):       # deterministic signal for every closed hour
        last = g.iloc[-1]; px = float(last.c); return pd.DataFrame([dict(avail=int(last.avail), sym=sym, side=1, close=px, atr=px * 0.01, vol_ratio=1.0, stop=float('nan'), score=1.0, setup=which)])
    monkeypatch.setattr(SH, 'core', fake_core); return feed, cfg, hour0, tmp_path
def jl(p): return [json.loads(x) for x in open(p)] if p.exists() else []
def test_shadow_restart_no_duplicate_order_and_state_recovered(fake):
    feed, cfg, hour0, d = fake; feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    orders = [r for r in jl(d / 'journal_S0.jsonl') if r['kind'] == 'order']; assert len(orders) == 1
    sh2 = Shadow(cfg, feed, d); sh2.step(feed.now_s + 5)                                      # restart in the same hour
    assert len([r for r in jl(d / 'journal_S0.jsonl') if r['kind'] == 'order']) == 1 and sh2.books['S0'].pos is not None
    assert any(r['kind'] == 'restart_recovered' for r in jl(d / 'shadow.jsonl'))
def _force_fill_then(feed, hour0, crash_at=None):
    m = feed.m1['ETHUSDC'].copy(); px = float(m.loc[m.t == hour0 - 60, 'c'].iloc[0])
    sel = (m.t >= hour0) & (m.t < hour0 + 180); m.loc[sel, ['o', 'h', 'l', 'c']] = [px, px * 1.0005, px * 0.9995, px]     # trade-through fill, far from stop/TP
    sel2 = (m.t >= hour0 + 180) & (m.t < hour0 + 4 * 3600); m.loc[sel2, ['o', 'h', 'l', 'c']] = [px, px * 1.001, px * 0.999, px]   # flat: no exit
    if crash_at: m.loc[m.t == crash_at, ['o', 'h', 'l', 'c']] = [px, px, px * 0.95, px * 0.96]
    feed.m1['ETHUSDC'] = m; return px
def test_shadow_catches_up_minutes_missed_during_downtime(fake):
    feed, cfg, hour0, d = fake; crash = hour0 + 2 * 3600; _force_fill_then(feed, hour0, crash)
    feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s); assert sh.books['S0'].pos is not None
    feed.now_s = hour0 + 3 * 3600 + 20; sh2 = Shadow(cfg, feed, d); sh2.manage(feed.now_s)            # restart after 3 h offline
    tr = [r for r in jl(d / 'journal_S0.jsonl') if r['kind'] == 'trade']
    assert sh2.books['S0'].pos is None and len(tr) == 1 and tr[0]['exit'] == 'stop' and tr[0]['t_exit'] == crash and tr[0]['R'] == pytest.approx(-1.0)
def test_shadow_missing_funding_skips_S5_with_reason(fake):
    feed, cfg, hour0, d = fake; feed.f['ETHUSDC'] = feed.f['ETHUSDC'][:50]; feed.now_s = hour0 + 20; Shadow(cfg, feed, d).step(feed.now_s)
    r5 = jl(d / 'journal_S5.jsonl'); assert any(r.get('reason', '').startswith('data_missing:funding') for r in r5) and not any(r['kind'] == 'order' for r in r5)
    assert any(r['kind'] == 'order' for r in jl(d / 'journal_S0.jsonl'))                     # S0 does not need funding -> still trades
def test_shadow_network_failure_never_trades_then_recovers(fake):
    feed, cfg, hour0, d = fake; feed.now_s = hour0 + 20; feed.fail = True; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    assert not any(r['kind'] == 'order' for r in jl(d / 'journal_S0.jsonl')) and any(r['kind'] == 'error' for r in jl(d / 'shadow.jsonl'))
    feed.fail = False; feed.now_s += 3600; sh.step(feed.now_s); assert any(r['kind'] == 'order' for r in jl(d / 'journal_S0.jsonl'))
def test_shadow_stale_hour_bar_is_rejected(fake):
    feed, cfg, hour0, d = fake; sh = Shadow(cfg, feed, d); feed.now_s = hour0 + 20
    real = feed.klines; feed.klines = lambda sym, iv, limit=500, start=None: real(sym, iv, limit, start).iloc[:-1] if iv == '1h' else real(sym, iv, limit, start)
    sh.step(feed.now_s); assert any('h1_stale' in r.get('reason', '') for r in jl(d / 'journal_S0.jsonl')) and not any(r['kind'] == 'order' for r in jl(d / 'journal_S0.jsonl'))
def test_shadow_waits_for_funding_record_instead_of_assuming_zero(fake):
    feed, cfg, hour0, d = fake; _force_fill_then(feed, hour0); feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    feed.now_s = hour0 + 300; sh.manage(feed.now_s); b = sh.books['S0']; assert b.pos.state == 'open'
    key = hour0 + 600; b.next_funding = key; feed.fund_delay = 10 ** 9                       # settlement at key, record not yet published
    feed.now_s = key + 300; sh.manage(feed.now_s); assert b.last_min == key - 60 and key not in b.funding    # paused, nothing assumed
    feed.now_s = key + 1200; sh.manage(feed.now_s)                                                       # > 15 min: documented fallback
    assert b.funding[key] == pytest.approx(1e-4) and b.last_min > key and b.pos.fund_bps == pytest.approx(1.0)
    assert any(r.get('reason') == 'funding_fallback_premiumIndex' for r in jl(d / 'journal_S0.jsonl'))

def test_shadow_refuses_research_only_strategies(tmp_path):
    with pytest.raises(NotImplementedError): Shadow(Cfg(symbols=('ETHUSDC',), strategies=('S0', 'Q1')), None, tmp_path)
def test_shadow_records_signal_and_unrealized_pnl(fake):
    feed, cfg, hour0, d = fake; _force_fill_then(feed, hour0); feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    assert any(r['kind'] == 'signal' and r['t'] == hour0 for r in jl(d / 'journal_S0.jsonl'))
    feed.now_s = hour0 + 600; sh.step(feed.now_s); st = json.loads((d / 'status.json').read_text())
    o = st['S0']['open']; assert o['state'] == 'open' and isinstance(o['unreal_usdc'], float) and o['unreal_usdc'] < 0   # flat price -> unrealized = -(exit costs)

def test_restart_keeps_trade_history_and_status(fake):
    feed, cfg, hour0, d = fake; crash = hour0 + 3600 + 120; _force_fill_then(feed, hour0, crash)
    feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s); feed.now_s = crash + 200; sh.manage(feed.now_s); sh.save()
    assert len(sh.books['S0'].eng.trades) == 1
    sh2 = Shadow(cfg, feed, d); sh2.save(); st = json.loads((d / 'status.json').read_text())
    assert st['S0']['trades'] == 1 and st['S0']['realized_usdc'] == pytest.approx(sh.books['S0'].eng.trades[0]['usdc'], abs=0.01)
def test_funding_schedule_unknown_blocks_instead_of_skipping_funding(fake):
    feed, cfg, hour0, d = fake; _force_fill_then(feed, hour0); feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    feed.now_s = hour0 + 300; sh.manage(feed.now_s); b = sh.books['S0']; assert b.pos.state == 'open'
    b.next_funding = 0; real = feed.premium; feed.premium = lambda sym: (_ for _ in ()).throw(SH.FeedError('down'))
    last = b.last_min; feed.now_s += 600; sh.manage(feed.now_s); assert b.last_min == last          # does not advance without a funding schedule
    feed.premium = real; sh.manage(feed.now_s); assert b.next_funding > 0 and b.last_min > last

def test_integration_real_strategy_code_48h_shadow_run(data, tmp_path):
    """End-to-end with the REAL strategy core (no monkeypatch): 48 h of 5-minute steps, all default strategies, OI and funding from the synthetic market."""
    m1, met, fund = data; feed = FakeFeed(m1)
    oi_t = ((pd.to_datetime(met.create_time) - pd.Timestamp('1970-01-01')) // pd.Timedelta('1s')).to_numpy().astype(np.int64) + 300; oi_v = met.sum_open_interest.to_numpy(float)
    feed.oi_hist = lambda sym, start_s: [(int(t), float(v)) for t, v in zip(oi_t, oi_v) if start_s <= t <= feed.now_s]
    feed.f['ETHUSDC'] = [(int(t) // 1000, float(r)) for t, r in zip(fund.calc_time, fund.last_funding_rate)]
    cfg = Cfg(symbols=('ETHUSDC',), z_thr=0.8); start = int(m1.t.iloc[0]) + 3600 * 1200; sh = Shadow(cfg, feed, tmp_path)
    for k in range(0, 48 * 3600, 300): feed.now_s = start + k + 20; sh.step(feed.now_s)
    J = {n: jl(tmp_path / f'journal_{n}.jsonl') for n in cfg.strategies}
    hours = 48; assert sh.last_hour == start + 47 * 3600
    assert not any(r['kind'] == 'error' for r in jl(tmp_path / 'shadow.jsonl'))
    assert sum(r['kind'] == 'signal' for n in J for r in J[n]) > 0                        # strategies really produced signals
    for n in J:                                                                            # every order is preceded by its signal, one per hour max
        sig_t = {r['t'] for r in J[n] if r['kind'] == 'signal'}
        assert all(r['t'] in sig_t for r in J[n] if r['kind'] == 'order')
        assert len([r for r in J[n] if r['kind'] == 'order']) <= hours
    st = json.loads((tmp_path / 'status.json').read_text()); assert set(st) == set(cfg.strategies) and all(v['equity'] > 0 for v in st.values())

def test_monitor_writes_1m_5m_15m_1h_structure(fake):
    feed, cfg, hour0, d = fake; feed.now_s = hour0 + 20; sh = Shadow(cfg, feed, d); sh.step(feed.now_s)
    snap = json.loads((d / 'market.json').read_text()); v = snap['ETHUSDC']
    assert set(v) == {'1m', '5m', '15m', '1h'} and snap['t'] == hour0
    for iv, mins in (('1m', 1), ('5m', 5), ('15m', 15), ('1h', 60)):
        assert v[iv]['bar_close_utc'] == v[iv]['bar_open_utc'] + 60 * mins and v[iv]['bar_close_utc'] <= feed.now_s   # closed bars only
        assert v[iv]['structure'] in ('uptrend (HH+HL)', 'downtrend (LH+LL)', 'range/mixed') and v[iv]['swing_low'] < v[iv]['swing_high']
    feed.fail = True; feed.now_s += 60; sh.step(feed.now_s); assert json.loads((d / 'market.json').read_text())['ETHUSDC']['5m']['status'] == 'data_missing'

def test_funding_scales_with_price_at_settlement():
    p = Position(order(1), C, {120: 0.0001}); p.on_minute(0, 100, 100.02, 99.9, 100); p.on_minute(60, 100, 100.3, 99.8, 100.1)
    p.on_minute(120, 101.0, 101.2, 100.9, 101.1); assert p.fund_bps == pytest.approx(1.0 * 101.0 / 100.0)
def test_order_qty_matches_rounded_notional():
    o, _ = Engine(C).plan('BTCUSDC', 1, 0, 100000.0, 1000.0, 1.0); assert o.qty == pytest.approx(0.003) and o.qty * 100000.0 == pytest.approx(o.notional)
def test_shadow_loads_real_exchange_filters(fake, tmp_path):
    feed, cfg, hour0, d = fake; cfg.qty_step['ETH'] = 0.5; cfg.min_notional['ETH'] = 999; Shadow(cfg, feed, d)
    assert cfg.qty_step['ETH'] == 0.001 and cfg.min_notional['ETH'] == 20.0 and any(r['kind'] == 'filters' for r in jl(d / 'shadow.jsonl'))
def test_shadow_oi_lag_identical_to_research(monkeypatch):
    f = SH.BinanceFeed(); monkeypatch.setattr(f, '_get', lambda path, **p: [dict(timestamp=1_700_000_100_000, sumOpenInterest='5')])
    assert f.oi_hist('ETHUSDC', 0) == [(1_700_000_100 + 300, 5.0)]
