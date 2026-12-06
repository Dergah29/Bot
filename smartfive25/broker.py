"""Signed Binance USDⓈ-M (USDC/USDT) futures REST broker for SmartFive V25 LIVE.

Hard gate: no state-changing request is sent unless the process environment contains
SMARTFIVE25_LIVE=I_UNDERSTAND_REAL_MONEY_IS_AT_RISK AND the broker was built with enabled=True.
Keys are read from the environment or from the old bot's config file; they are never printed or logged.
Protective stops use the Algo Order service (POST /fapi/v1/algoOrder, algoType=CONDITIONAL) as required by Binance since Dec 2025."""
import hashlib, hmac, json, math, os, pathlib, re, time, urllib.parse
import requests

LIVE_TOKEN = 'I_UNDERSTAND_REAL_MONEY_IS_AT_RISK'
MAINNET = 'https://fapi.binance.com'
TESTNET = 'https://testnet.binancefuture.com'
CID_OK = re.compile(r'^[\.A-Z\:/a-z0-9_-]{1,36}$')

class LiveDisabled(RuntimeError): pass
class Uncertain(RuntimeError): pass          # the exchange may or may not have executed the request

def load_keys(path=None):
    """env BINANCE_API_KEY/SECRET, else the old bot config ({"exchange": {"key", "secret"}})."""
    k, s = os.environ.get('BINANCE_API_KEY', ''), os.environ.get('BINANCE_API_SECRET', '')
    if k and s: return k, s
    p = pathlib.Path(path or '/root/smartfive-v7-live/runtime/config.json')
    if p.exists():
        d = json.loads(p.read_text()).get('exchange', {})
        return d.get('key', ''), d.get('secret', '')
    return '', ''

def floor_step(x, step): return math.floor(x / step + 1e-9) * step
def ceil_step(x, step): return math.ceil(x / step - 1e-9) * step
def fmt(x): return ('%.10f' % x).rstrip('0').rstrip('.')

class Broker:
    def __init__(self, key='', secret='', base=MAINNET, enabled=False, timeout=10):
        self._key, self._secret, self.base, self.enabled, self.timeout = key, secret, base, enabled, timeout
        self.s = requests.Session(); self.offset_ms = 0; self.filters = {}
    def __repr__(self): return f'Broker(base={self.base}, enabled={self.enabled}, key=***)'
    def live_ok(self): return self.enabled and os.environ.get('SMARTFIVE25_LIVE') == LIVE_TOKEN and bool(self._key and self._secret)
    def _guard(self):
        if not self.live_ok(): raise LiveDisabled('real order placement disabled (enabled flag / SMARTFIVE25_LIVE / keys)')
    # ---------------- HTTP ----------------
    def _req(self, method, path, params=None, signed=False):
        """GET: up to 3 tries. Mutations: exactly ONE try; any transport error -> Uncertain (never replayed blindly)."""
        p = dict(params or {}); tries = 3 if method == 'GET' else 1
        if method != 'GET': self._guard()
        last = None
        for k in range(tries):
            q = dict(p)
            if signed: q['timestamp'] = int(time.time() * 1000 + self.offset_ms); q['recvWindow'] = 5000
            qs = urllib.parse.urlencode(q)
            if signed: qs += '&signature=' + hmac.new(self._secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
            try:
                r = self.s.request(method, f'{self.base}{path}?{qs}', headers={'X-MBX-APIKEY': self._key} if self._key else {}, timeout=self.timeout)
            except requests.RequestException as e:
                last = repr(e)
                if method != 'GET': raise Uncertain(f'{path}: {last}')
                time.sleep(1 + k); continue
            try: body = r.json()
            except ValueError: body = {}
            if r.status_code == 200: return body
            code = body.get('code') if isinstance(body, dict) else None
            if r.status_code in (418, 429) or r.status_code >= 500 or code in (-1006, -1007):
                if method != 'GET': raise Uncertain(f'{path}: HTTP {r.status_code} {code}')
                time.sleep(float(r.headers.get('Retry-After', 2 ** k))); last = f'HTTP {r.status_code}'; continue
            return dict(error=True, code=code, msg=(body.get('msg', '') if isinstance(body, dict) else ''), http=r.status_code)
        return dict(error=True, code=-1, msg=last or 'unavailable')
    def sync_time(self):
        st = self._req('GET', '/fapi/v1/time'); self.offset_ms = int(st['serverTime'] - time.time() * 1000); return self.offset_ms
    # ---------------- read-only ----------------
    def load_filters(self, symbols):
        info = self._req('GET', '/fapi/v1/exchangeInfo')
        for s in info.get('symbols', []):
            if s['symbol'] in symbols:
                f = {x['filterType']: x for x in s['filters']}
                self.filters[s['symbol']] = dict(step=float(f['LOT_SIZE']['stepSize']), mstep=float(f.get('MARKET_LOT_SIZE', f['LOT_SIZE'])['stepSize']),
                                                 tick=float(f['PRICE_FILTER']['tickSize']), min_notional=float(f.get('MIN_NOTIONAL', {}).get('notional', 5)), status=s.get('status'))
        missing = [s for s in symbols if s not in self.filters]
        if missing: raise RuntimeError(f'symbols not listed: {missing}')
        return self.filters
    def balance(self, asset):
        r = self._req('GET', '/fapi/v3/balance', signed=True)
        if not isinstance(r, list): raise RuntimeError(f'balance unavailable: {r.get("code") if isinstance(r, dict) else r}')
        row = next((x for x in r if x['asset'] == asset), None)
        if row is None: raise RuntimeError(f'no {asset} balance row')
        return float(row['balance']), float(row.get('availableBalance', row['balance']))
    def positions(self):
        r = self._req('GET', '/fapi/v3/positionRisk', signed=True)
        if not isinstance(r, list): raise RuntimeError('positions unavailable - never assume flat')
        return {x['symbol']: dict(qty=float(x['positionAmt']), entry=float(x['entryPrice']), mark=float(x.get('markPrice') or 0)) for x in r if abs(float(x['positionAmt'])) > 0}
    def one_way_mode(self):
        r = self._req('GET', '/fapi/v1/positionSide/dual', signed=True)
        return isinstance(r, dict) and str(r.get('dualSidePosition')).lower() == 'false'
    def open_orders(self, sym=None):
        a = self._req('GET', '/fapi/v1/openOrders', {'symbol': sym} if sym else {}, signed=True)
        b = self._req('GET', '/fapi/v1/openAlgoOrders', {'symbol': sym} if sym else {}, signed=True)
        if not isinstance(a, list) or not isinstance(b, list): raise RuntimeError('open orders unavailable')
        return [dict(cid=o['clientOrderId'], sym=o['symbol'], algo=False) for o in a] + [dict(cid=o['clientAlgoId'], sym=o['symbol'], algo=True) for o in b]
    def order(self, sym, cid):
        """-> dict(status, executed, avg) ; status 'NOT_FOUND' only if the exchange says so, 'UNKNOWN' otherwise."""
        r = self._req('GET', '/fapi/v1/order', dict(symbol=sym, origClientOrderId=cid), signed=True)
        if isinstance(r, dict) and r.get('error'): return dict(status='NOT_FOUND' if r.get('code') == -2013 else 'UNKNOWN', executed=0.0, avg=0.0)
        return dict(status=r['status'], executed=float(r.get('executedQty', 0)), avg=float(r.get('avgPrice') or 0), order_id=r.get('orderId'))
    def algo(self, cid):
        r = self._req('GET', '/fapi/v1/algoOrder', dict(clientAlgoId=cid), signed=True)
        if isinstance(r, dict) and r.get('error'): return dict(status='NOT_FOUND' if r.get('code') in (-2013, -4104) else 'UNKNOWN')
        return dict(status=r.get('algoStatus', 'UNKNOWN'), actual_order_id=r.get('actualOrderId') or None)
    def realized(self, sym, since_ms):
        """sum of realized PnL, commissions and funding (all in quote asset) since `since_ms`."""
        r = self._req('GET', '/fapi/v1/income', dict(symbol=sym, startTime=int(since_ms), limit=1000), signed=True)
        if not isinstance(r, list): raise RuntimeError('income unavailable')
        out = dict(REALIZED_PNL=0.0, COMMISSION=0.0, FUNDING_FEE=0.0)
        for x in r:
            if x['incomeType'] in out: out[x['incomeType']] += float(x['income'])
        return out
    def commission(self, sym):
        r = self._req('GET', '/fapi/v1/commissionRate', {'symbol': sym}, signed=True)
        return None if r.get('error') else (float(r['makerCommissionRate']), float(r['takerCommissionRate']))
    # ---------------- state-changing (guarded) ----------------
    def max_leverage(self, sym):
        r = self._req('GET', '/fapi/v1/leverageBracket', dict(symbol=sym), signed=True)
        rows = r if isinstance(r, list) else []
        br = next((x for x in rows if x.get('symbol') == sym), {}).get('brackets', [])
        return int(max((b.get('initialLeverage', 0) for b in br), default=0)) or None
    def set_leverage(self, sym, lev):
        """sets min(requested, symbol maximum). Returns the leverage actually confirmed by the exchange (sizing never depends on it)."""
        mx = self.max_leverage(sym); use = min(lev, mx) if mx else lev
        r = self._req('POST', '/fapi/v1/leverage', dict(symbol=sym, leverage=use), signed=True)
        if r.get('error'): raise RuntimeError(f'leverage {use}x rejected for {sym}: {r.get("code")} {r.get("msg")}')
        return int(r.get('leverage', use))
    def entry(self, sym, side, qty, price, cid):
        f = self.filters[sym]; q = floor_step(qty, f['step']); px = floor_step(price, f['tick']) if side == 1 else ceil_step(price, f['tick'])
        r = self._req('POST', '/fapi/v1/order', dict(symbol=sym, side='BUY' if side == 1 else 'SELL', type='LIMIT', timeInForce='GTX', quantity=fmt(q), price=fmt(px), newClientOrderId=cid), signed=True)
        return dict(ok=not r.get('error'), code=r.get('code'), msg=r.get('msg'), qty=q, price=px)
    def stop(self, sym, side, qty, trigger, cid):
        """reduce-only STOP_MARKET for `qty` in the Algo service (can coexist with an older stop -> replace-then-cancel is possible)."""
        assert CID_OK.match(cid)
        f = self.filters[sym]; px = floor_step(trigger, f['tick']) if side == 1 else ceil_step(trigger, f['tick'])
        r = self._req('POST', '/fapi/v1/algoOrder', dict(algoType='CONDITIONAL', symbol=sym, side='SELL' if side == 1 else 'BUY', type='STOP_MARKET', triggerPrice=fmt(px),
                                                         quantity=fmt(floor_step(qty, f['step'])), reduceOnly='true', workingType='CONTRACT_PRICE', clientAlgoId=cid, newOrderRespType='ACK'), signed=True)
        return dict(ok=not r.get('error'), code=r.get('code'), msg=r.get('msg'), trigger=px)
    def tp(self, sym, side, qty, price, cid):
        f = self.filters[sym]; px = ceil_step(price, f['tick']) if side == 1 else floor_step(price, f['tick'])
        r = self._req('POST', '/fapi/v1/order', dict(symbol=sym, side='SELL' if side == 1 else 'BUY', type='LIMIT', timeInForce='GTX', quantity=fmt(floor_step(qty, f['step'])),
                                                     price=fmt(px), reduceOnly='true', newClientOrderId=cid), signed=True)
        return dict(ok=not r.get('error'), code=r.get('code'), msg=r.get('msg'), price=px)
    def cancel(self, sym, cid, algo=False):
        r = self._req('DELETE', '/fapi/v1/algoOrder' if algo else '/fapi/v1/order', dict(clientAlgoId=cid) if algo else dict(symbol=sym, origClientOrderId=cid), signed=True)
        return dict(ok=not r.get('error') or r.get('code') in (-2011, -2013), code=r.get('code'))
    def market_close(self, sym, side, qty, cid):
        if qty <= 0: return dict(ok=True, skipped=True)
        r = self._req('POST', '/fapi/v1/order', dict(symbol=sym, side='SELL' if side == 1 else 'BUY', type='MARKET', quantity=fmt(floor_step(qty, self.filters[sym]['mstep'])),
                                                     reduceOnly='true', newClientOrderId=cid), signed=True)
        return dict(ok=not r.get('error'), code=r.get('code'), msg=r.get('msg'))
