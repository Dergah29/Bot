"""V26 read-only market observer and paper conditional orders.
Run with python -m smartfive25.v26_observer --maker 0 --taker 0.0004
Fees must be specified (or fetched by --account-readonly). No real orders.
"""
import argparse,json,queue,threading,time,fcntl
from pathlib import Path
from dataclasses import asdict
from .shadow import BinanceFeed
from .v26_signal import candidate,H1_FETCH,M5_FETCH
from .v26_risk import Fees,plan,account_audit
from .v26_paper import Paper,StreamGate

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
            while not stop.is_set():
                d=json.loads(ws.recv()).get('data',{})
                if d.get('e')=='markPriceUpdate':
                    # bounded queue; fail closed on overrun, don't silently use stale prices
                    out.put((d['s'],float(d['p']),int(d['E'])),timeout=1)
                    delay=1
        except Exception as e:
            print(json.dumps(dict(event='stream_disconnect',error=type(e).__name__)),flush=True)
            # signal the consumer to discard pending entries, flag open paper positions uncertain
            # Drop buffered marks on a transport error, then notify consumer.
            while True:
                try: out.get_nowait()
                except queue.Empty: break
            out.put_nowait(None)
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
    ap.add_argument('--state',default='./v26_paper_state')
    ap.add_argument('--loss-cap',type=float,default=None)
    a=ap.parse_args()
    syms=tuple(dict.fromkeys(a.symbols.split(',')))
    if not syms or any(s not in SYMBOLS for s in syms) or not 0<a.equity<=100000: ap.error('invalid symbols/equity')
    state=Path(a.state); state.mkdir(parents=True,exist_ok=True)
    # One process per state directory. Lock is held until process exits.
    lock=open(state/'observer.lock','a')
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: ap.error('state already in use')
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
    run_config=dict(symbols=list(syms),fees={s:asdict(fees[s]) for s in syms})
    paper=Paper(a.equity,loss_cap=a.loss_cap,state_path=state/'paper.json',run_config=run_config)
    marks=queue.Queue(maxsize=500); setups=queue.Queue(maxsize=50); stop=threading.Event()
    # Separate REST signal worker so WebSocket risk events are not blocked by historical requests.
    def scan():
        last=0; hourly={}
        while not stop.is_set():
            now=int(feed.now()); minute=now//60*60
            if minute<=last or now-minute<2:
                stop.wait(0.5); continue
            last=minute
            for s in syms:
                try:
                    if stop.is_set(): break
                    hour=minute//3600*3600
                    if s not in hourly or hourly[s][0]!=hour:
                        h=feed.klines(s,'1h',H1_FETCH)
                        if len(h) and int(h.t.iloc[-1])+3600==hour: hourly[s]=(hour,h)
                    else: h=hourly[s][1]
                    q,f,m=[feed.klines(s,iv,lim) for iv,lim in [('15m',100),('5m',M5_FETCH),('1m',100)]]
                    setup,why=candidate(s,h,q,f,m,minute)
                    if setup: setups.put(setup,timeout=1)
                    else: print(json.dumps(dict(event='reject',symbol=s,reason=why)),flush=True)
                except Exception as e:
                    print(json.dumps(dict(event='scan_error',symbol=s,error=type(e).__name__)),flush=True)
    threading.Thread(target=stream,args=(syms,marks,stop),daemon=True).start()
    threading.Thread(target=scan,daemon=True).start()
    gate=StreamGate(syms)
    def emit(ev):
        if ev: print(json.dumps(ev),flush=True)
    def pause(reason,now):
        gate.reset()
        emit(paper.interrupt(reason,now))
        while True:
            try: setups.get_nowait()
            except queue.Empty: break
    try:
        while not stop.is_set():
            now=feed.now()
            if not gate.check(now):
                pause('stale_stream',now)
            try: msg=marks.get(timeout=1)
            except queue.Empty: continue
            now=feed.now()
            if msg is None:
                pause('disconnect',now)
                continue
            if not gate.check(now): pause('stale_stream',now)
            s,price,ms=msg
            if not gate.accept(s,price,ms,now): continue
            # Valid marks can settle uncertain restored trades even while other
            # symbols are recovering. New entries require full stream readiness.
            emit(paper.mark(s,price,ms/1000,fees[s]))
            while not setups.empty():
                st=setups.get_nowait(); sym=st.symbol
                if not gate.ready or st.decided<gate.ready_since or sym not in gate.latest or now>=st.expires: continue
                if now-gate.latest[sym][1]/1000>gate.max_age: continue
                if st.side*(gate.latest[sym][0]-st.trigger)>=0: continue
                if audit and (audit[sym]['positions'] or audit[sym]['has_open_order']): continue
                fs={x['filterType']:x for x in info[sym]['filters']}
                step=max(float(fs['LOT_SIZE']['stepSize']),float(fs['MARKET_LOT_SIZE']['stepSize']))
                p,why=plan(st,paper.equity,paper.free,fees[sym],step,float(fs['MIN_NOTIONAL']['notional']))
                if p and paper.submit(sym,p,now): emit(paper.history[-1])
                else: emit(dict(event='risk_reject',symbol=sym,reason=why if p is None else 'portfolio_limit'))
    except KeyboardInterrupt: pass
    finally:
        stop.set()
        paper.save()
        lock.close()

if __name__=='__main__': main()
