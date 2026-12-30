import json
from datetime import datetime, timedelta
from math import exp, log
from pathlib import Path

import pytest

from hosted.smile_dynamics import mapped, price, profile, remaining, scenarios
from hosted.spx_smile import Smile, black

S=Smile(7400,.999,(.005,-.09,6.),7300,7500)


@pytest.mark.parametrize('delta',[False,True])
def test_digital_matches_call_spreads(delta):
    f=7411
    def call(k):
        w,_=mapped(S,f,k,.83,delta)
        return .999*black(f,k,w,'c')
    def tail(k):
        return (call(k-.01)-call(k+.01))/.02
    assert price(S,f,.999,7375,.83,delta)==pytest.approx(tail(7375)-tail(7400),abs=2e-8)
    assert price(S,S.forward,S.discount,7375,1.,delta)==pytest.approx(S.price(7375,7400))
    with pytest.raises(ValueError):
        mapped(S,f,9000,.83,delta)


def test_equal_forward_delta_and_flat_smile():
    k=7390
    f=7425
    s=.84
    w,_=mapped(S,f,k,s,True)
    d1=log(f/k)/w+w/2
    prior_k=S.forward*exp((w/s)**2/2-(w/s)*d1)
    assert S.deviation(prior_k)==pytest.approx(w/s,abs=1e-11)
    assert mapped(S,f,k,s,False)[0]==pytest.approx(s*S.deviation(k))
    flat=Smile(7400,1,(.005,0,0),7300,7500)
    vals=scenarios(flat,f,690,23400,7400,[i/78 for i in range(79)])
    assert vals==pytest.approx([vals[0]]*4)


def test_earlier_full_sessions_only():
    def bars(d):
        return [dict(d=str(d+timedelta(minutes=i*5)),o=100,c=100+i)
                for i in range(1,79)]
    raw=[]
    for day in range(1,16):
        raw.extend(bars(datetime(2026,12,day,9,30)))
    dates,c=profile(json.dumps(raw),'2026-12-14')
    assert len(dates)==8 and dates[-1]=='2026-12-11'
    for row in raw:
        if row['d'][:10]>='2026-12-14':
            row['c']=1
    assert profile(json.dumps(raw),'2026-12-14')[1]==pytest.approx(c)
    assert remaining(c,0,12600)==1
    assert remaining(c,6300,12600)==remaining(c,11700,23400)
    with pytest.raises(ValueError):
        profile(json.dumps(raw),'2026-12-08')


def test_identical_replay_sample():
    h=json.loads((Path(__file__).parents[1]/'hosted/matched_history.json').read_text())
    rows=[r['fillReplay'] for s in h[-5:] for r in s['ranges']]
    assert sum(q['count'] for q in rows)==54
    for s in h[-5:]:
        for r in s['ranges']:
            assert max(r['fillReplay']['dynamics']['dates'])<s['day']
    mape=[sum(abs(q['dynamics'][k]/q['market']-1) for q in rows)*10
          for k in ('strikeLinear','deltaLinear','strikeProfile','deltaProfile')]
    assert mape==pytest.approx([8.6178,10.1806,6.3631,7.5410],abs=.0001)
