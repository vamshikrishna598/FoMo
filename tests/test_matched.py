import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hosted.matched import minute_books, print_checks, range_rows, score_trades


def test_same_field_and_holdout():
    chain={k:{side:dict(LastPric=x,ClsPric=999,TtlTradgVol=1,FinInstrmNm=side)
              for side,x in zip(('CE','PE'),quotes)}
           for k,quotes in [(25350,(369,303.25)),(25400,(345,330)),(25450,(320.5,351.95))]}
    def prices():
        return [x['price'] for x in print_checks(25400,27,.06,chain,'exchange')]
    assert prices()==pytest.approx([344.1897,327.0397],abs=.001)
    chain[25400]['CE']['LastPric']=800
    chain[25400]['PE']['LastPric']=21
    assert prices()==pytest.approx([344.1897,327.0397],abs=.001)
    del chain[25350]['CE']['LastPric']
    assert not prices()


def fill(i,t,p,n):
    return dict(
        trade_id=str(i),
        ticker="range",
        created_time=datetime.fromtimestamp(t, timezone.utc).isoformat(),
        yes_price_dollars=p,
        count_fp=n,
    )


def test_time_alignment_and_price_independence():
    trades=[fill(1,63,.21,1),fill(2,126,.28,3),fill(3,183,.32,4)]
    lo={60:(.51,.55),120:(.59,.61),180:(.71,.73)}
    hi={60:(.31,.35),120:(.29,.31),240:(.15,.20)}
    def score(target=None):
        return score_trades('range',trades+trades,60,lo,hi,target)
    s=score({60:(.2,.22)})
    assert (s['total'],s['matched'],s['observed'])==(3,2,1)
    assert 'bid' not in s
    assert s['price']==pytest.approx(.275)
    assert s['market']==pytest.approx(.2625)
    trades[1]['yes_price_dollars']=.92
    assert score()['price']==s['price']
    assert score()['market']!=s['market']


def test_no_bad_books():
    with pytest.raises(ValueError):
        minute_books({'ticker':'other'},'wanted')
    assert not score_trades('range',[fill(1,63,.23,1)],60,{60:(.45,.42)},{60:(.1,.2)})['matched']


def test_history_coverage():
    ledger=json.loads((Path(__file__).parents[1]/'hosted/matched_history.json').read_text())
    assert len(ledger)==7
    assert all(len(d['nifty'])==len(d['ranges'])==2 for d in ledger)
    items=[x for d in ledger for x in d['ranges']]
    assert sum(i['matched'] for i in items)==49
    assert sum(i['total'] for i in items)==56
    assert sum(i['inside'] for i in items)==48
    assert len(range_rows(items))==9
