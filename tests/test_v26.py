import pandas as pd
import pytest
from smartfive25.v26_signal import Setup,closed
from smartfive25.v26_risk import Fees,plan
from smartfive25.v26_paper import Paper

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
