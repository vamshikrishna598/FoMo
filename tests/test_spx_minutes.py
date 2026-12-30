import json
from datetime import datetime
from pathlib import Path

import pytest

from hosted.spx_minutes import NY, at_fill, levels, price_fills
from hosted.spx_smile import Smile

DAY='2026-12-29'
START=datetime.fromisoformat(DAY+'T09:30').replace(tzinfo=NY).timestamp()
RAW=DAY+',09:30:00,0,0,7411,7380;09:31:00,1,0,7432'
S=Smile(7400,1,(.005,0,0),7250,7550)


def test_minute_end_and_no_future_data():
    quotes=levels(json.dumps(RAW),DAY)
    assert quotes=={START+60:7411,START+120:7432}
    assert levels(json.dumps(RAW.replace('09:31','09:32')),DAY).get(START+120) is None
    for data in (RAW+' '+RAW,RAW.replace('7411','NaN'),RAW.replace(DAY,'2026-12-24')):
        with pytest.raises(ValueError):
            levels(json.dumps(data),DAY)


def test_fills_held_out_and_separate_samples():
    def run(tape,px):
        row=dict(ticker='KXINX-26DEC29H1600-B7387',smile=.2,openingSpot=7400,
                 matched=1,_fills=[(START+2,1,px,False),(START+60.5,2,.3,True)])
        price_fills(DAY,[row],S,lambda _:json.dumps(tape))
        return row['fillReplay']
    a=run(RAW,.1)
    b=run(RAW.replace('7432','7200'),.7)
    assert a['count']==2 and a['opens']==1
    assert a['model']==b['model'] and a['market']!=b['market']
    assert a['matchedModel']==at_fill(S,7411,60.5,23400,7375)
    assert a['model']==pytest.approx((at_fill(S,7400,2,23400,7375)+2*a['matchedModel'])/3)
    assert run('',.1)['count']==1
    assert 'matchedModel' not in run('',.1)
    with pytest.raises(ValueError):
        at_fill(S,7400,12600,12600,7375)


def test_saved_replay_coverage():
    data=json.loads((Path(__file__).parents[1]/'hosted/matched_history.json').read_text())
    rows=[r for d in data[-5:] for r in d['ranges']]
    assert sum(r['fillReplay']['count'] for r in rows)==54
    assert sum(r['fillReplay']['opens'] for r in rows)==5
    assert sum(r['matched'] for r in rows)==49
    assert all(('matchedModel' in r['fillReplay'])==bool(r['matched']) for r in rows)
