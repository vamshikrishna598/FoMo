import json
from datetime import datetime, timezone

import pytest

from hosted.intraday import NY, LOWS, capture, comparison, sample
from hosted.matched import score_trades, opening_ranges
from hosted.spx_smile import black, WINGS

DAY = '2026-12-30'
START = int(datetime(2026,12,30,9,30,tzinfo=NY).timestamp())
CLOSE = START + 390*60


def chain(ts):
    rows = []
    for s,offset in WINGS:
        k = 7400+offset
        mid = black(7400,k,.006,s)
        rows.append(dict(symbol=f'SPXW261230{s.upper()}{k*1000:08d}',strike=k,
                         option_type='call' if s=='c' else 'put',bid=mid-.01,ask=mid+.01,
                         bid_date=ts*1000,ask_date=ts*1000))
    return rows


def test_delayed_poll():
    now = [START]
    def wait(seconds):
        now[0]+=seconds
    def fetch(day,token):
        assert day==DAY
        return chain(now[0]-900)
    out = capture(START,CLOSE,'test',fetch,lambda:now[0],wait)
    assert all(len(out[k])==60 for k in LOWS)
    assert out[7375][0]['last']==START+15
    assert out[7400][-1]['last']==START+1785
    assert 0<out[7400][0]['model']<1


@pytest.mark.parametrize('bad',[{'bid':1000},{'ask_date':(START+90)*1000},
                                {'symbol':'SPX261230C07400000'},{'bid_date':START*1000},
                                {'ask_date':None}])
def test_invalid_strip(bad):
    rows=chain(START+45)
    rows[0].update(bad)
    with pytest.raises((KeyError,ValueError)):
        sample(rows,START,CLOSE,START+945)


def test_no_lookahead_and_common_weights():
    def fill(t,n):
        return dict(trade_id=str(t),ticker='X',created_time=datetime.fromtimestamp(
            START+t,timezone.utc).isoformat(),yes_price_dollars=t/200,count_fp=n)
    trades=[fill(10,10),fill(20,1),fill(50,3),fill(110,8)]
    forecasts=[dict(first=START+t-1,last=START+t,model=p) for t,p in [(15,.2),(45,.3)]]
    a={START:(.5,.52),START+60:(.4,.42)}
    b={START:(.2,.22),START+60:(.2,.22)}
    r=score_trades('X',trades+trades,START,a,b,forecasts=forecasts)
    assert (r['total'],r['matched'])==(4,2)
    assert r['smile']==pytest.approx(.275)
    assert r['market']==pytest.approx(.2125)
    assert r['price']==pytest.approx(.3)
    assert not score_trades('X',trades,START,a,b,forecasts=[])['matched']


def test_publication_and_missing_second_contract():
    def get(url):
        if '/trades?' in url:
            ticker=url.split('ticker=')[1].split('&')[0]
            return json.dumps(dict(trades=[dict(ticker=ticker,trade_id='1',count_fp=1,
                yes_price_dollars=.29,created_time='2026-12-30T14:30:24Z')]))
        ticker=url.split('/markets/')[1].split('/')[0]
        b=next((v for k,v in [('7374',.8),('7399',.5),('7424',.2)] if k in ticker),.28)
        return json.dumps(dict(ticker=ticker,candlesticks=[dict(end_period_ts=START,
                    yes_bid=dict(close_dollars=b),yes_ask=dict(close_dollars=b+.02))]))
    q=sample(chain(START+15),START,CLOSE,START+915)
    f={7375:[q[7375]],7400:[]}
    def publish():
        ranges=opening_ranges(DAY,get,7400,hour=16,forecasts=f)
        return comparison(DAY,lambda _:json.dumps(dict(day=DAY,samples=1,ranges=ranges)),16)
    card=publish()
    assert card['checks'][0]['price']==pytest.approx(.3)
    assert card['price']==q[7375]['model']
    assert card['checks'][1]['price'] is None
    f[7400]=[q[7400]]
    assert all(x['matched']==1 for x in publish()['checks'])
    f[7375]=f[7400]=[]
    assert publish()['basis']=='unavailable'
    with pytest.raises(ValueError):
        comparison(DAY,lambda _:json.dumps(dict(day='2026-12-29',samples=1)),16)
