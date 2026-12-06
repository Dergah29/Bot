"""SmartFive V25 SHADOW runner. Public market data only: NO API keys, NO orders, live trading impossible (Cfg.validate).
Every enabled strategy runs in its OWN virtual account (independent equity, limits, journal and trade history).

    python -m smartfive25.shadow --state ./v25_state            # run
    python -m smartfive25.shadow --selftest                      # verify every endpoint/symbol; exit code 1 on any failure

Pipeline per closed bar (same `strategies.core` and `engine` code as the historical replay):
  hourly  : 1h klines + OI history + funding history -> S0..S5, S7 candidates for the bar that just closed
  minutely: 1m + 5m klines -> S6 candidates
  always  : open virtual positions are advanced minute by minute from the last processed minute (catch-up after downtime),
            funding is charged at real settlement times (from /fapi/v1/fundingRate; waits up to 15 min for publication).
Data that is missing or stale is NEVER replaced: the strategy is skipped for that bar and `data_missing:<what>` is journaled."""
import argparse, json, pathlib, sys, time
import numpy as np, pandas as pd, requests
from .config import Cfg, NEEDS
from .engine import Engine, engine_restore, position_dump, position_load, Position
from .strategies import core, ema, known_swings

BASE = 'https://fapi.binance.com'
HOURLY = ('S0', 'S1', 'S2', 'S3', 'S4', 'S5', 'S7', 'D1')
MINUTE = ('S6',)
NOT_IN_SHADOW = ('Q1', 'G1')   # rejected in research; their live data pipeline (30-day 1m boundary history, intraday VWAP) is intentionally not built

class FeedError(RuntimeError): pass

class BinanceFeed:
    """Thin REST client: retries with backoff, honours 418/429 (Retry-After), never returns partial/zero-filled data."""
    def __init__(self, base=BASE, timeout=10):
        self.s = requests.Session(); self.base = base; self.timeout = timeout; self.offset = 0.0; self.used_weight = 0
    def _get(self, path, **p):
        last = None
        for k in range(4):
            try:
                r = self.s.get(self.base + path, params=p, timeout=self.timeout)
                self.used_weight = int(r.headers.get('X-MBX-USED-WEIGHT-1M', 0) or 0)
                if r.status_code == 200: return r.json()
                if r.status_code in (418, 429): time.sleep(float(r.headers.get('Retry-After', 30))); last = f'HTTP {r.status_code}'; continue
                last = f'HTTP {r.status_code} {r.text[:200]}'
                if 400 <= r.status_code < 500: break          # bad request / unknown symbol: do not hammer
            except requests.RequestException as e: last = repr(e)
            time.sleep(2 * (k + 1))
        raise FeedError(f'{path} {p.get("symbol", "")}: {last}')
    def sync_time(self):
        st = self._get('/fapi/v1/time')['serverTime'] / 1000; self.offset = st - time.time(); return self.offset
    def now(self): return time.time() + self.offset
    def klines(self, sym, interval, limit=500, start=None):
        p = dict(symbol=sym, interval=interval, limit=limit)
        if start is not None: p['startTime'] = int(start * 1000)
        now_ms = self.now() * 1000; rows = [k for k in self._get('/fapi/v1/klines', **p) if k[6] < now_ms]   # CLOSED bars only
        return pd.DataFrame(dict(t=[k[0] // 1000 for k in rows], o=[float(k[1]) for k in rows], h=[float(k[2]) for k in rows], l=[float(k[3]) for k in rows],
                                 c=[float(k[4]) for k in rows], v=[float(k[5]) for k in rows], tb=[float(k[9]) for k in rows]))
    def oi_hist(self, sym, start_s):
        """[(known_at_s, open_interest)]; known_at = period end + 300 s (identical to research). Official docs: timestamp = END of the 5m period; only the latest month is served; empty periods are omitted."""
        out = []; st = int(start_s * 1000)
        while True:
            d = self._get('/futures/data/openInterestHist', symbol=sym, period='5m', limit=500, startTime=st)
            if not d: break
            out += [(int(x['timestamp']) // 1000 + 300, float(x['sumOpenInterest'])) for x in d]   # +300 s: SAME conservative lag as the research data (parity)
            if len(d) < 500: break
            st = int(d[-1]['timestamp']) + 1
        return out
    def funding_hist(self, sym, limit=100):
        return [(int(x['fundingTime']) // 1000, float(x['fundingRate'])) for x in self._get('/fapi/v1/fundingRate', symbol=sym, limit=limit)]
    def premium(self, sym):
        d = self._get('/fapi/v1/premiumIndex', symbol=sym); return float(d['lastFundingRate']), int(d['nextFundingTime']) // 1000
    def symbols(self):
        return {s['symbol']: s for s in self._get('/fapi/v1/exchangeInfo')['symbols']}

def h1_frame(k):
    g = k.copy(); g['bt'] = g.t; g['avail'] = g.t + 3600; return g
def m5_frame(k):
    g = k.copy(); g['bt'] = g.t; g['avail'] = g.t + 300; return g

class Book:
    """One strategy = one virtual account."""
    def __init__(self, name, cfg, sdir):
        self.name = name; self.cfg = cfg; self.f = open(sdir / f'journal_{name}.jsonl', 'a')
        self.eng = Engine(cfg, journal=self.log); self.pos = None; self.last_min = 0; self.next_funding = 0; self.funding = {}; self.fund_wait_since = 0; self.unreal = None
    def log(self, rec): self.f.write(json.dumps(dict(rec, strategy=self.name), default=float) + '\n'); self.f.flush()
    def dump(self):
        return dict(engine=self.eng.state(), pos=position_dump(self.pos) if self.pos is not None else None, last_min=self.last_min,
                    next_funding=self.next_funding, funding={str(k): v for k, v in self.funding.items()})
    def load(self, d):
        engine_restore(self.eng, d['engine']); self.last_min = d['last_min']; self.next_funding = d.get('next_funding', 0)
        self.funding = {int(k): v for k, v in d.get('funding', {}).items()}
        if d['pos'] is not None:
            self.pos = position_load(d['pos'], self.cfg, self.funding); self.eng.busy_until = 1 << 62
        else: self.eng.busy_until = -1
        jf = pathlib.Path(self.f.name)                       # trade history survives restarts (rebuilt from the append-only journal)
        self.eng.trades = [r for r in (json.loads(x) for x in open(jf)) if r.get('kind') == 'trade'] if jf.exists() else []

def tf_view(k):
    """Read-only market structure of one timeframe (closed bars only). Used for monitoring/journal, NOT for trading decisions."""
    if len(k) < 60: return dict(status='data_missing', bars=len(k))
    c = k.c.to_numpy(float); h = k.h.to_numpy(float); l = k.l.to_numpy(float); e20, e50 = ema(c, 20)[-1], ema(c, 50)[-1]
    H1, H2, L1, L2 = known_swings(h, l, 3, 3); hh, hl = H1[-1] > H2[-1], L1[-1] > L2[-1]
    struct = 'uptrend (HH+HL)' if hh and hl else 'downtrend (LH+LL)' if (not hh and not hl) else 'range/mixed'
    bos = 'up (close > last swing high)' if c[-1] > H1[-1] else 'down (close < last swing low)' if c[-1] < L1[-1] else 'inside'
    t_open = int(k.t.iloc[-1]); t_close = t_open + (int(k.t.iloc[-1] - k.t.iloc[-2]) if len(k) > 1 else 60)
    return dict(close=c[-1], bar_open_utc=t_open, bar_close_utc=t_close, bar_close_baku=time.strftime('%Y-%m-%d %H:%M', time.gmtime(t_close + 4 * 3600)), ema20=round(e20, 6), ema50=round(e50, 6), ema_trend='up' if e20 > e50 else 'down',
                swing_high=float(H1[-1]), swing_low=float(L1[-1]), prev_swing_high=float(H2[-1]), prev_swing_low=float(L2[-1]), structure=struct, break_state=bos)

class Shadow:
    def __init__(self, cfg, feed, state_dir):
        bad = [n for n in cfg.strategies if n in NOT_IN_SHADOW]
        if bad: raise NotImplementedError(f'strategies {bad} are research-only (rejected); remove them from Cfg.strategies')
        self.cfg = cfg; self.feed = feed; self.S = pathlib.Path(state_dir); self.S.mkdir(parents=True, exist_ok=True)
        self.books = {n: Book(n, cfg, self.S) for n in cfg.strategies}; self.last_hour = 0; self.last_minute = 0
        self.oi = {s: [] for s in cfg.symbols}; self.h1 = {}; self.g = open(self.S / 'shadow.jsonl', 'a')
        self.load_filters()
        sf = self.S / 'state.json'
        if sf.exists():
            d = json.loads(sf.read_text()); self.last_hour = d['last_hour']; self.last_minute = d['last_minute']
            for n, b in self.books.items():
                if n in d['books']: b.load(d['books'][n])
            self.event(kind='restart_recovered', last_hour=self.last_hour, open=[n for n, b in self.books.items() if b.pos is not None])
    def load_filters(self):
        """Replace the approximate lot-step / min-notional defaults with the exchange's real filters (exchangeInfo)."""
        try: info = self.feed.symbols()
        except Exception as e: self.event(kind='warn', reason='exchangeInfo_unavailable_using_config_defaults', err=repr(e)[:150]); return
        for sym in self.cfg.symbols:
            si = info.get(sym); base = sym[:-4]
            if si is None: self.event(kind='warn', reason='symbol_not_listed', sym=sym); continue
            f = {x['filterType']: x for x in si.get('filters', [])}
            step = float(f.get('MARKET_LOT_SIZE', f.get('LOT_SIZE', {})).get('stepSize', 0) or 0); mn = float(f.get('MIN_NOTIONAL', {}).get('notional', 0) or 0)
            if step > 0: self.cfg.qty_step[base] = max(step, float(f.get('LOT_SIZE', {}).get('stepSize', step) or step))
            if mn > 0: self.cfg.min_notional[base] = mn
            self.event(kind='filters', sym=sym, qty_step=self.cfg.qty_step.get(base), min_notional=self.cfg.min_notional.get(base))
    def event(self, **rec): self.g.write(json.dumps(rec, default=float) + '\n'); self.g.flush()
    def save(self):
        d = dict(last_hour=self.last_hour, last_minute=self.last_minute, books={n: b.dump() for n, b in self.books.items()})
        tmp = self.S / 'state.tmp'; tmp.write_text(json.dumps(d, default=float)); tmp.replace(self.S / 'state.json')
        status = {}
        for n, b in self.books.items():
            T = b.eng.trades
            status[n] = dict(equity=round(b.eng.equity, 2), trades=len(T), mean_R=round(float(np.mean([x['R'] for x in T])), 3) if T else None,
                             realized_usdc=round(sum(x['usdc'] for x in T), 2), halted=b.eng.halted, open=None if b.pos is None else dict(sym=b.pos.o.sym, side=b.pos.o.side, state=b.pos.state, unreal_usdc=getattr(b, 'unreal', None)))
        (self.S / 'status.json').write_text(json.dumps(status, indent=1, default=float))
    # ---------- data with integrity checks ----------
    def _data(self, sym, hour, need):
        """returns (dict of inputs, missing_reasons)"""
        miss = []; d = {}
        try:
            k = self.feed.klines(sym, '1h', 1000)
            if not len(k) or int(k.t.iloc[-1]) + 3600 != hour: miss.append('h1_stale')
            d['g'] = h1_frame(k)
        except Exception as e: miss.append('h1_fetch'); self.event(kind='error', t=hour, sym=sym, err=repr(e)); return d, miss
        self.h1[sym] = d['g']
        if 'oi' in need:
            try:
                st = (self.oi[sym][-1][0] - 300 + 1) if self.oi[sym] else hour - 29 * 86400
                self.oi[sym] = (self.oi[sym] + self.feed.oi_hist(sym, st))[-12000:]
            except Exception as e: self.event(kind='error', t=hour, sym=sym, err=repr(e))
            ok = [x for x in self.oi[sym] if x[0] <= hour]
            if not ok or hour - ok[-1][0] > self.cfg.oi_max_age_s: miss.append('oi')
            d['oi_t'] = np.array([x[0] for x in self.oi[sym]], np.int64); d['oi_v'] = np.array([x[1] for x in self.oi[sym]], float)
        else: d['oi_t'] = np.array([], np.int64); d['oi_v'] = np.array([])
        if 'funding' in need:
            try: f = [x for x in self.feed.funding_hist(sym, 100) if x[0] <= hour]
            except Exception as e: f = []; self.event(kind='error', t=hour, sym=sym, err=repr(e))
            if len(f) < 92: miss.append('funding')
            d['f_t'] = np.array([x[0] for x in f], np.int64); d['f_v'] = np.array([x[1] for x in f], float)
        else: d['f_t'] = np.array([], np.int64); d['f_v'] = np.array([])
        return d, miss
    def hourly(self, hour):
        active = [n for n in self.books if n in HOURLY]; cands = {n: [] for n in active}
        need_all = set().union(*[NEEDS[n] for n in active]) if active else set()
        for sym in self.cfg.symbols:
            d, miss = self._data(sym, hour, need_all)
            for n in active:
                bad = [m for m in miss if m.split('_')[0] in NEEDS[n] or m in ('h1_fetch', 'h1_stale')]
                if bad: self.books[n].log(dict(kind='reject', t=hour, sym=sym, reason='data_missing:' + ','.join(bad))); continue
                C = core(d['g'], None, None, d['oi_t'], d['oi_v'], d['f_t'], d['f_v'], sym, self.cfg, n)
                if len(C):
                    for rec in C[C.avail == hour].to_dict('records'): self.books[n].log(dict(kind='signal', t=hour, **rec)); cands[n].append(rec)
        for n in active:
            b = self.books[n]; o = b.eng.on_candidates(hour, cands[n])     # also marks the hour as processed (restart-safe)
            if o is not None: self._open(b, o)
        self.last_hour = hour
    def monitor(self, minute):
        """1m / 5m / 15m / 1h market-structure snapshot for every symbol -> market.json (+ history in market.jsonl)."""
        snap = dict(t=minute)
        for sym in self.cfg.symbols:
            v = {}
            for iv, lim in (('1m', 300), ('5m', 300), ('15m', 300), ('1h', 300)):
                try: v[iv] = tf_view(self.feed.klines(sym, iv, lim))
                except Exception as e: v[iv] = dict(status='data_missing', err=repr(e)[:120])
            snap[sym] = v
        (self.S / 'market.json').write_text(json.dumps(snap, indent=1, default=float))
        with open(self.S / 'market.jsonl', 'a') as f: f.write(json.dumps(snap, default=float) + '\n')
    def minutely(self, minute):
        if self.cfg.monitor and minute % (60 * self.cfg.monitor_every_min) == 0: self.monitor(minute)
        if 'S6' not in self.books: self.last_minute = minute; return
        b = self.books['S6']; cands = []
        for sym in self.cfg.symbols:
            try:
                m1 = self.feed.klines(sym, '1m', 200); g5 = m5_frame(self.feed.klines(sym, '5m', 500)); g = self.h1.get(sym)
                if g is None: g = h1_frame(self.feed.klines(sym, '1h', 1000)); self.h1[sym] = g
            except Exception as e: b.log(dict(kind='reject', t=minute, sym=sym, reason='data_missing:fetch')); self.event(kind='error', t=minute, sym=sym, err=repr(e)); continue
            if not len(m1) or int(m1.t.iloc[-1]) + 60 != minute or not len(g5) or int(g5.avail.iloc[-1]) < minute - 300 or int(g.avail.iloc[-1]) < minute - 3600:
                b.log(dict(kind='reject', t=minute, sym=sym, reason='data_missing:stale_m1_m5_h1')); continue
            C = core(g, g5, m1, np.array([], np.int64), np.array([]), np.array([], np.int64), np.array([]), sym, self.cfg, 'S6')
            if len(C):
                for rec in C[C.avail == minute].to_dict('records'): b.log(dict(kind='signal', t=minute, **rec)); cands.append(rec)
        o = b.eng.on_candidates(minute, cands) if cands or minute > b.eng.last_signal_t else None
        if o is not None: self._open(b, o)
        self.last_minute = minute
    def _open(self, b, o):
        b.pos = Position(o, self.cfg, b.funding); b.last_min = o.t - 60
        try: _, b.next_funding = self.feed.premium(o.sym)
        except Exception as e: b.next_funding = 0; self.event(kind='error', t=o.t, sym=o.sym, err=repr(e))
    def manage(self, now):
        for n, b in self.books.items():
            if b.pos is None: continue
            sym = b.pos.o.sym
            try: bars = self.feed.klines(sym, '1m', 1500, start=b.last_min + 60)       # catch-up from the last processed minute
            except Exception as e: self.event(kind='error', t=now, sym=sym, err=repr(e)); continue
            if not len(bars):
                if now - b.last_min > 600: b.log(dict(kind='warn', t=now, reason='no_new_1m_bars_10min'))
                continue
            for r in bars.itertuples():
                if r.t <= b.last_min: continue
                if r.t > b.last_min + 60: b.log(dict(kind='warn', t=int(r.t), reason='minute_gap', missing=int((r.t - b.last_min) // 60 - 1)))
                if b.pos.state == 'open' and not b.next_funding:
                    try: _, b.next_funding = self.feed.premium(sym)
                    except Exception as e: self.event(kind='error', t=now, sym=sym, err=repr(e)); b.log(dict(kind='warn', t=now, reason='funding_schedule_unknown_waiting')); break
                if b.pos.state == 'open' and b.next_funding and r.t >= b.next_funding // 60 * 60:
                    key = b.next_funding // 60 * 60
                    if key not in b.funding:
                        try:
                            for ft, rate in self.feed.funding_hist(sym, 5):
                                b.funding[ft // 60 * 60] = rate
                        except Exception as e: self.event(kind='error', t=now, sym=sym, err=repr(e))
                    if key not in b.funding:
                        if not b.fund_wait_since: b.fund_wait_since = now
                        if now - b.fund_wait_since < 900: break               # wait for the settlement record; never assume 0
                        try: lr, _ = self.feed.premium(sym)
                        except Exception as e: self.event(kind='error', t=now, sym=sym, err=repr(e)); break
                        b.funding[key] = lr; b.log(dict(kind='warn', t=key, reason='funding_fallback_premiumIndex', rate=lr))
                    b.fund_wait_since = 0
                    try: _, nf = self.feed.premium(sym); b.next_funding = nf if nf > key else key + 8 * 3600
                    except Exception: b.next_funding = key + 8 * 3600
                b.last_min = int(r.t); res = b.pos.on_minute(int(r.t), r.o, r.h, r.l, r.c)
                if b.pos.state == 'open':
                    o = b.pos.o; b.unreal = round((o.side * (r.c - o.limit) / o.limit * 1e4 - self.cfg.exit_cost_bps - b.pos.fund_bps) / 1e4 * o.notional, 2)
                if res is not None:
                    b.eng.on_result(res); b.pos = None; b.unreal = None; b.funding.clear(); break
    def step(self, now):
        now = int(now); hour = now // 3600 * 3600; minute = now // 60 * 60
        if hour > self.last_hour and now - hour >= 10:
            if self.last_hour and hour - self.last_hour > 3600: self.event(kind='warn', t=hour, reason='missed_hours_not_backfilled', n=(hour - self.last_hour) // 3600 - 1)
            self.hourly(hour)
        if minute > self.last_minute and now - minute >= 3: self.minutely(minute)
        self.manage(now); self.save()

def selftest(cfg, feed):
    ok = True; now = int(feed.now())
    def chk(name, cond, info=''):
        nonlocal ok; ok &= bool(cond); print(('PASS ' if cond else 'FAIL ') + name, info, flush=True)
    try:
        off = feed.sync_time(); chk('server time sync', abs(off) < 5, f'offset {off:.2f}s'); now = int(feed.now())
        info = feed.symbols()
    except Exception as e: chk('exchangeInfo/time', False, repr(e)); return 1
    for s in cfg.symbols:
        si = info.get(s); chk(f'{s} listed & TRADING', si is not None and si.get('status') == 'TRADING')
        if si:
            lot = next((f for f in si['filters'] if f['filterType'] == 'MARKET_LOT_SIZE'), {}); mn = next((f for f in si['filters'] if f['filterType'] == 'MIN_NOTIONAL'), {})
            print(f'     stepSize {lot.get("stepSize")} (config {cfg.qty_step.get(s[:-4])}) minNotional {mn.get("notional")} (config {cfg.min_notional.get(s[:-4])})')
        for name, fn in (('1h klines', lambda: feed.klines(s, '1h', 1000)), ('1m klines', lambda: feed.klines(s, '1m', 200)), ('OI hist 5m', lambda: feed.oi_hist(s, now - 2 * 86400)),
                         ('funding hist', lambda: feed.funding_hist(s, 100)), ('premiumIndex', lambda: feed.premium(s))):
            try:
                x = fn(); n = len(x) if hasattr(x, '__len__') else 1
                if name == '1h klines': chk(f'{s} {name}', n >= 1000 - 1 and int(x.t.iloc[-1]) + 3600 > now - 3600, f'{n} bars, taker vol present: {bool((x.tb > 0).any())}')
                elif name == 'OI hist 5m': chk(f'{s} {name}', n > 0 and now - x[-1][0] < 1800, f'{n} points, last age {now - x[-1][0] if n else None}s')
                elif name == 'funding hist': chk(f'{s} {name}', n >= 92, f'{n} settlements (S5 needs >= 92)')
                else: chk(f'{s} {name}', n > 0, str(x)[:60] if name == 'premiumIndex' else f'{n}')
            except Exception as e: chk(f'{s} {name}', False, repr(e))
    print('SELFTEST', 'OK' if ok else 'FAILED'); return 0 if ok else 1

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--state', default='./v25_state'); ap.add_argument('--selftest', action='store_true'); a = ap.parse_args()
    cfg = Cfg(); feed = BinanceFeed()
    if a.selftest: sys.exit(selftest(cfg, feed))
    feed.sync_time(); sh = Shadow(cfg, feed, a.state); last_sync = time.time()
    while True:
        try:
            if time.time() - last_sync > 3600: feed.sync_time(); last_sync = time.time()
            sh.step(feed.now())
        except Exception as e: sh.event(kind='error', t=int(time.time()), err=repr(e))
        time.sleep(5)

if __name__ == '__main__': main()
