import pandas as pd
import numpy as np
from dataclasses import replace
import pytest
from smartfive25.v26_signal import Setup,closed,candidate,H1_WARMUP,H1_FETCH,M5_FETCH
from smartfive25.strategies import ema
from smartfive25.v26_risk import Fees,plan
from smartfive25.v26_paper import Paper,StreamGate

def test_closed_no_future():
    t=list(range(0,61*60,60))
    f=pd.DataFrame(dict(t=t,o=1.,h=2.,l=.5,c=1.,v=1.))
    assert len(closed(f,60,3600))==60
    with pytest.raises(ValueError): closed(f.drop(index=10),60,3600)

def example(side=1):
    return Setup('ETHUSDC',side,0,100,99 if side==1 else 101,180)

def test_size_and_costs():
    p,why=plan(example(),100,100,Fees(0,.0004),.001,5)
    assert why=='ok' and p.risk<=1 and p.collateral<=50 and p.target>p.entry
    assert p.collateral>=p.qty*p.entry*.024
    assert plan(example(),100,100,Fees(0,.0004),.001,1000)[0] is None

def test_conditional_paper():
    fees=Fees(0,.0004)
    p,_=plan(example(),100,100,fees,.001,5)
    b=Paper()
    assert b.submit('ETHUSDC',p)
    assert b.mark('ETHUSDC',99.9,1,fees) is None
    assert b.mark('ETHUSDC',100,2,fees)['event']=='paper_entry'
    r=b.mark('ETHUSDC',99,3,fees)
    assert r['reason']=='stop' and r['pnl']<0 and not b.slots

def test_expired_and_gap():
    fees=Fees(0,.0004)
    p,_=plan(example(),100,100,fees,.001,5)
    b=Paper(); assert b.submit('ETHUSDC',p)
    assert b.mark('ETHUSDC',100,180,fees)['event']=='expired_or_invalidated'
    assert b.submit('ETHUSDC',p)
    assert b.mark('ETHUSDC',105,1,fees)['event']=='entry_gap_rejected'

def test_portfolio_rejects_same_direction():
    fees=Fees(0,.0004)
    p,_=plan(example(),100,100,fees,.001,5)
    b=Paper(); assert b.submit('ETHUSDC',p)
    assert not b.submit('BTCUSDC',p)


NOW=H1_FETCH*3600

def market(n,interval,closes,volume=None):
    c=np.asarray(closes,dtype=float)
    return pd.DataFrame(dict(t=np.arange(NOW-n*interval,NOW,interval),
                             o=c,h=c+.2,l=c-.2,c=c,v=np.ones(n) if volume is None else volume))

def signal_fixture(side=1):
    h=market(H1_FETCH,3600,np.linspace(80,100,H1_FETCH))
    t=np.arange(100)
    q=market(100,900,80+.12*t+1.0*np.sin(t*2*np.pi/12))
    vol=np.ones(M5_FETCH); vol[-1]=2
    f=market(M5_FETCH,300,np.linspace(90,100,M5_FETCH),vol)
    m=market(100,60,np.full(100,100.))
    m.loc[97,['o','h','l','c','v']]=[100.,100.55,99.95,100.5,2.]
    m.loc[98,['o','h','l','c','v']]=[100.45,100.5,100.18,100.24,1.]
    m.loc[99,['o','h','l','c','v']]=[100.24,100.36,100.20,100.32,1.]
    if side==-1:
        for frame in (h,q,f,m):
            oldh=frame.h.copy(); oldl=frame.l.copy()
            frame['o']=200-frame.o; frame['c']=200-frame.c
            frame['h']=200-oldl; frame['l']=200-oldh
    return h,q,f,m

@pytest.mark.parametrize('side',[1,-1])
def test_real_signal_and_future_invariance(side):
    frames=signal_fixture(side)
    first,why=candidate('ETHUSDC',*frames,NOW)
    # Non-vacuous: must actually emit a signal in BOTH directions.
    assert why=='ok' and first is not None and first.side==side
    assert first.decided==NOW and first.expires==NOW+180
    mutated=[]
    for frame,iv in zip(frames,(3600,900,300,60)):
        future=pd.DataFrame(dict(t=[NOW,NOW+iv],o=[200.,5.],h=[300.,10.],l=[1.,1.],c=[250.,2.],v=[999.,999.]))
        mutated.append(pd.concat([frame,future],ignore_index=True))
    assert candidate('ETHUSDC',*mutated,NOW)==(first,'ok')

@pytest.mark.parametrize('count',[240,H1_WARMUP-1])
def test_ema_insufficient_history_rejected(count):
    h,q,f,m=signal_fixture()
    result,why=candidate('ETHUSDC',h.tail(count),q,f,m,NOW)
    assert result is None and why.startswith('data:')

def test_ema_warmup_stability():
    # Stress the initial seed; long history reduces its remaining influence.
    x=np.r_[np.full(800,1000.),np.linspace(85,115,H1_FETCH)]
    full=ema(x,200)[-1]; warm=ema(x[-H1_FETCH:],200)[-1]
    assert abs(full-warm)/full < .0001

def test_false_breakout_rejected():
    h,q,f,m=signal_fixture()
    m.loc[98,['o','h','l','c']]=[100.45,100.5,99.85,99.95]
    assert candidate('ETHUSDC',h,q,f,m,NOW)==(None,'no_confirmed_breakout_retest')

def test_m5_volume_rejected():
    h,q,f,m=signal_fixture()
    f.loc[f.index[-1],'v']=1
    assert candidate('ETHUSDC',h,q,f,m,NOW)==(None,'m5_volume')

def test_no_retest_rejected():
    h,q,f,m=signal_fixture()
    m.loc[98,['o','h','l','c']]=[100.45,100.6,100.42,100.49]
    assert candidate('ETHUSDC',h,q,f,m,NOW)==(None,'no_confirmed_breakout_retest')

def test_stream_recovers_without_financial_halt():
    b=Paper(); g=StreamGate(['ETHUSDC','BTCUSDC'])
    assert not g.accept('ETHUSDC',100,1000,10)
    assert not g.ready and not b.halted
    assert g.accept('ETHUSDC',100,10000,10)
    assert g.accept('BTCUSDC',100,10000,10) and g.ready
    assert not g.accept('ETHUSDC',100,9999,10)
    assert not g.check(16)
    b.interrupt('stale_stream',16)
    assert not b.halted and not g.ready
    assert g.accept('ETHUSDC',100,17000,17)
    assert g.accept('BTCUSDC',100,17000,17) and g.ready

def test_disconnect_cancels_pending_and_uncertain_close():
    fees=Fees(0,.0004); p,_=plan(example(),100,100,fees,.001,5)
    b=Paper(); assert b.submit('ETHUSDC',p)
    b.interrupt('disconnect',1)
    assert not b.slots and not b.halted
    assert b.submit('ETHUSDC',p)
    assert b.mark('ETHUSDC',100,2,fees)['event']=='paper_entry'
    b.interrupt('disconnect',3)
    assert b.slots['ETHUSDC'].uncertain and not b.halted
    assert not b.submit('BTCUSDC',replace(p,side=-1))
    r=b.mark('ETHUSDC',100,4,fees)
    assert r['reason']=='stream_gap' and r['valid'] is False
    assert not b.halted and not b.slots

def test_persistent_closed_trade_and_pending(tmp_path):
    fees=Fees(0,.0004); p,_=plan(example(),100,100,fees,.001,5)
    path=tmp_path/'paper.json'
    b=Paper(state_path=path); assert b.submit('ETHUSDC',p)
    b.mark('ETHUSDC',100,1,fees)
    b.mark('ETHUSDC',p.target,2,fees)
    eq=b.equity; peak=b.peak; history=len(b.history)
    assert b.submit('ETHUSDC',p)
    restored=Paper(state_path=path)
    assert restored.equity==eq and restored.peak==peak
    assert len(restored.history)==history+2 and not restored.slots
    assert restored.history[-1]['reason']=='restart'

def test_persistent_open_trade_uncertain(tmp_path):
    fees=Fees(0,.0004); p,_=plan(example(),100,100,fees,.001,5)
    path=tmp_path/'paper.json'; b=Paper(state_path=path)
    b.submit('ETHUSDC',p); b.mark('ETHUSDC',100,1,fees)
    b=Paper(state_path=path)
    assert b.slots['ETHUSDC'].filled>0 and b.slots['ETHUSDC'].uncertain
    assert not b.halted
    r=b.mark('ETHUSDC',99.5,2,fees)
    assert r['valid'] is False
    assert len(Paper(state_path=path).history)==len(b.history)

def test_corrupt_state_not_overwritten(tmp_path):
    p=tmp_path/'paper.json'; p.write_text('broken')
    with pytest.raises(ValueError): Paper(state_path=p)
    assert p.read_text()=='broken'

def test_config_mismatch_not_overwritten(tmp_path):
    p=tmp_path/'paper.json'
    Paper(state_path=p,run_config={'fee':.0004})
    old=p.read_text()
    with pytest.raises(ValueError): Paper(state_path=p,run_config={'fee':.0005})
    assert p.read_text()==old

@pytest.mark.parametrize('equity,cap',[(100,10),(50,5),(500,10)])
def test_loss_cap_default(equity,cap):
    assert Paper(equity).loss_cap==cap
    with pytest.raises(ValueError): Paper(equity,loss_cap=cap+.01)

def test_financial_halt_is_persistent(tmp_path):
    fees=Fees(0,.0004); p,_=plan(example(),100,100,fees,.001,5)
    path=tmp_path/'paper.json'
    b=Paper(state_path=path,loss_cap=1)
    assert b.submit('ETHUSDC',p)
    b.mark('ETHUSDC',100,1,fees); b.mark('ETHUSDC',97,2,fees)
    assert b.halted and b.equity<99
    b=Paper(state_path=path,loss_cap=1); b.interrupt('disconnect')
    assert b.halted and not b.submit('ETHUSDC',p)

def test_reserved_risk_cannot_exceed_remaining_loss_budget():
    p,_=plan(example(),100,100,Fees(0,.0004),.001,5)
    b=Paper(loss_cap=1)
    assert b.submit('ETHUSDC',p)
    assert not b.submit('BTCUSDC',replace(p,side=-1))

def test_drawdown_from_peak_halts():
    b=Paper()
    b.peak=120.; b.equity=107.9
    b._check_halt()
    assert b.halted
