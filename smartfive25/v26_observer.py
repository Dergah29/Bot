"""V26 read-only market observer and paper conditional orders.
Run with python -m smartfive25.v26_observer --maker 0 --taker 0.0004
Fees must be specified (or fetched by --account-readonly). No real orders.
"""
import argparse,json,queue,threading,time
from .shadow import BinanceFeed
from .v26_signal import candidate
from .v26_risk import Fees,plan,account_audit
from .v26_paper import Paper

SYMBOLS=('BTCUSDC','ETHUSDC','SOLUSDC','BNBUSDC','XRPUSDC')

def stream(symbols, out, stop):
    import websocket
    streams='/'.join(s.lower()+'@markPrice@1s' for s in symbols)
    url='wss://fstream.binance.com/market/stream?streams='+streams
    delay=1
    while not stop.is_set():
        ws=None
        try:
            ws=websocket.create_connection(url,timeout=10)
            delay=1
            while not stop.is_set():
                d=json.loads(ws.recv()).get('data',{})
                if d.get('e')=='markPriceUpdate':
                    # bounded queue; fail closed on overrun, don't silently use stale prices
                    out.put((d['s'],float(d['p']),int(d['E'])),timeout=1)
        except Exception as e:
            print(json.dumps(dict(event='stream_disconnect',error=type(e).__name__)),flush=True)
            # signal the consumer to discard pending entries, flag open paper positions uncertain
            try: out.put(None,timeout=1)
            except queue.Full: stop.set()
            stop.wait(delay); delay=min(delay*2,30)
        finally:
            if ws: ws.close()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--symbols',default=','.join(SYMBOLS))
    ap.add_argument('--equity',type=float,default=100)
    ap.add_argument('--maker',type=float)
    ap.add_argument('--taker',type=float)
    ap.add_argument('--account-readonly',action='store_true')
    a=ap.parse_args()
    syms=tuple(dict.fromkeys(a.symbols.split(',')))
    if not syms or any(s not in SYMBOLS for s in syms) or not 0<a.equity<=100000: ap.error('invalid symbols/equity')
    feed=BinanceFeed(); feed.sync_time(); info=feed.symbols()
    if a.account_readonly:
        from .broker import Broker,load_keys
        # Constructor compatibility checked separately; never enable mutations.
        key,secret=load_keys()
        broker=Broker(key,secret,enabled=False)
        if not key or not secret: ap.error('read-only account credentials unavailable')
        broker.sync_time()
        audit=account_audit(broker,syms)
        print(json.dumps(dict(event='account_audit',data=audit)),flush=True)
        fees={s:Fees(audit[s]['maker'],audit[s]['taker']) for s in syms}
    else:
        if a.maker is None or a.taker is None: ap.error('specify both actual fee rates or --account-readonly')
        fees={s:Fees(a.maker,a.taker) for s in syms}
        audit={}
    paper=Paper(a.equity); marks=queue.Queue(maxsize=500); setups=queue.Queue(maxsize=50); stop=threading.Event()
    # Separate REST signal worker so WebSocket risk events are not blocked by historical requests.
    def scan():
        last=0
        while not stop.is_set():
            now=int(feed.now()); minute=now//60*60
            if minute<=last or now-minute<2:
                stop.wait(0.5); continue
            last=minute
            for s in syms:
                try:
                    if stop.is_set(): break
                    h,q,f,m=[feed.klines(s,iv,lim) for iv,lim in [('1h',240),('15m',100),('5m',100),('1m',100)]]
                    setup,why=candidate(s,h,q,f,m,minute)
                    if setup: setups.put(setup,timeout=1)
                    else: print(json.dumps(dict(event='reject',symbol=s,reason=why)),flush=True)
                except Exception as e:
                    print(json.dumps(dict(event='scan_error',symbol=s,error=type(e).__name__)),flush=True)
    threading.Thread(target=stream,args=(syms,marks,stop),daemon=True).start()
    threading.Thread(target=scan,daemon=True).start()
    latest={}; connected=False
    try:
        while not stop.is_set():
            try: msg=marks.get(timeout=1)
            except queue.Empty: continue
            if msg is None:
                connected=False; latest.clear()
                for s in list(paper.slots):
                    if not paper.slots[s].filled: del paper.slots[s]
                if paper.slots:
                    paper.halted=True
                    print(json.dumps(dict(event='paper_halted',reason='open_positions_during_stream_gap')),flush=True)
                continue
            s,price,ms=msg
            if s not in fees or abs(feed.now()-ms/1000)>5:
                connected=False; latest.clear()
                paper.halted=True
                for sym in list(paper.slots):
                    if not paper.slots[sym].filled: del paper.slots[sym]
                print(json.dumps(dict(event='paper_halted',reason='stale_stream')),flush=True)
                continue
            if s in latest and ms<=latest[s][1]: continue
            latest[s]=(price,ms); connected=True
            ev=paper.mark(s,price,ms/1000,fees[s])
            if ev: print(json.dumps(ev),flush=True)
            while not setups.empty():
                st=setups.get_nowait(); sym=st.symbol
                if not connected or sym not in latest or feed.now()-latest[sym][1]/1000>5 or feed.now()>=st.expires: continue
                if st.side*(latest[sym][0]-st.trigger)>=0: continue # already crossed: no late entry
                if audit and (audit[sym]['positions'] or audit[sym]['has_open_order']): continue
                fs={x['filterType']:x for x in info[sym]['filters']}
                step=max(float(fs['LOT_SIZE']['stepSize']),float(fs['MARKET_LOT_SIZE']['stepSize']))
                p,why=plan(st,paper.equity,paper.free,fees[sym],step,float(fs['MIN_NOTIONAL']['notional']))
                if p and paper.submit(sym,p): print(json.dumps(dict(event='paper_conditional',symbol=sym,plan=p.__dict__)),flush=True)
                else: print(json.dumps(dict(event='risk_reject',symbol=sym,reason=why if p is None else 'portfolio_limit')),flush=True)
    except KeyboardInterrupt: pass
    finally: stop.set()

if __name__=='__main__': main()
