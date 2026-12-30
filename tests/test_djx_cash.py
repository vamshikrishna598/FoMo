from datetime import date, datetime, timedelta
import pytest
import numpy as np
from hosted import djx_cash as m
from hosted.traded import AmericanOption, DOW


def test_cash_american():
    for side in ('put','call'):
        val=m.american(100,100,side,.04,.21,30,[])
        assert val==pytest.approx(AmericanOption(100,30,side).price_binomial(100,.04,.21,250,q=0))
        with_cash=m.american(100,100,side,.04,.21,30,[(10,1.)])
        assert (with_cash>val)==(side=='put')
    assert m.prepaid(100,0,10,[(0,1),(10,2),(11,3)])==98


def test_no_backfill(monkeypatch):
    at=datetime.fromisoformat('2026-12-29T15:27:33-05:00')
    ago=at-timedelta(seconds=33)
    e=date(2027,1,15)
    obs={'DIA':[(ago,504.08),(at+timedelta(seconds=1),501)],'Dow':[(ago,50486.2)]}
    prior=(at-timedelta(days=1),dict.fromkeys(DOW,220),.04,np.full(30,.25),np.eye(30))
    def run():
        return m.matched_replay(at,e,obs,prior,[(500,'put')],{})
    with pytest.raises(ValueError,match='No synchronized DIA option'):
        run()
    for k,cb,ca,pb,pa in [(499,8.1,9.75,2.45,3.10),(504,4.75,6.15,3.85,5.30)]:
        obs[e,k,'call']=[(ago,(cb,ca))]
        obs[e,k,'put']=[(ago,(pb,pa))]
    monkeypatch.setattr(m,'simulate_djx',lambda *a:a)
    args=run()[0]
    assert args[0]==pytest.approx(504.862)
    assert m.align(at,obs)['DIA'][1]==504.08
    obs[e,499,'put']=[(at-timedelta(seconds=61),(2.45,3.1))]
    with pytest.raises(ValueError,match='Unbracketed'):
        run()
