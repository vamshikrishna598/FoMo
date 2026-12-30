import json
from datetime import datetime
from pathlib import Path

import pytest

from hosted.matched import NY, daily_ranges, retain_opening, trades_in_window
from hosted.spx_smile import OPEN_URL, VOL_URL, WINGS

DAY='2026-12-29'
START=int(datetime(2026,12,29,9,30,tzinfo=NY).timestamp())
MARKS=json.loads((Path(__file__).parents[1]/'hosted/spx_marks.json').read_text())[DAY]['marks']


def free_source(url):
    if 'sina.com.cn' in url:
        return json.dumps('2026-12-29,09:30:00,0,0,7400,7418.97')
    if url==OPEN_URL:
        return (b'<tr><td>Dec 29, 2026</td><td>1</td><td>7,406.85</td><td></td><td></td></tr>'
                b'<tr><td>Dec 28, 2026</td><td>7,418.97</td><td>1</td><td></td><td></td></tr>')
    if url==VOL_URL:
        return b'DATE,OPEN,CLOSE\n12/28/2026,9.78,10.33\n12/29/2026,7.71,10.46\n'
    if 'chartexchange.com' in url:
        code=url.split('spxw20261229')[1].split('/')[0]
        k=int(code[1:])
        px=MARKS[WINGS.index((code[0],k-7420))]
        return (f'SPXW261229{code[0].upper()}{1000*k:08d}'
                f'<span class="cx-pb-time">Dec 28, 2026</span>'
                f'<span title="Last Price">{px}</span>').encode()
    assert 'external-api-read.kalshi.com' in url
    if '/trades?' in url:
        assert f'min_ts={START}&max_ts={START+1800}' in url
        ticker=url.split('ticker=')[1].split('&')[0]
        return json.dumps(dict(trades=[dict(ticker=ticker,trade_id='1',count_fp=1,
            yes_price_dollars=.29,created_time='2026-12-29T14:30:24Z')]))
    ticker=url.split('/markets/')[1].split('/')[0]
    b=next((v for k,v in [('7374',.8),('7399',.5),('7424',.2)] if k in ticker),.28)
    return json.dumps(dict(ticker=ticker,candlesticks=[dict(end_period_ts=START,
                yes_bid=dict(close_dollars=b),yes_ask=dict(close_dollars=b+.02))]))


def run(broken='never',override=None):
    def get(url):
        if broken in url:
            if override is not None:
                return override
            raise TimeoutError()
        return free_source(url)
    return daily_ranges(DAY,get)['digital']


def test_both_ranges():
    a,b=run()['checks']
    assert [r['interval'] for r in (a,b)]==['[7,375, 7,400)','[7,400, 7,425)']
    assert [a['smile'],b['smile']]==pytest.approx([.235182259,.317984272])
    assert a['openReplication']==pytest.approx(.3)
    assert a['priorVix']==10.33 and a['smileCount']==8
    assert all(r['matched']==r['observed']==1 and r['price']==pytest.approx(.3) for r in (a,b))


@pytest.mark.parametrize('missing',[OPEN_URL,VOL_URL,'chartexchange.com'])
def test_no_target_calibration(missing):
    for r in run(missing)['checks']:
        assert 'smile' not in r and r['smileIssue']
        assert r['market']==.29 and r['matched']==1


def test_missing_leg_and_missing_trade():
    a,b=run('T7374')['checks']
    assert not a['matched'] and a['total']==1 and a['market'] is None
    assert b['matched']==1
    assert run('B7412')['checks'][1]['total'] is None
    assert run('ticker=','{"trades":[]}')['checks'][1]['issue']=='No trades in window'


def test_retry_same_session_only():
    old=run(VOL_URL)
    new=run('T7374')
    merged=retain_opening(old,new)
    assert all('smile' in r and r['matched']==1 for r in merged['checks'])
    assert retain_opening(merged,run('https'))==merged
    assert retain_opening(merged,dict(new,date='2026-12-30'))['checks'][0]['matched']==0


def test_wrong_session_and_snapshot_coverage():
    assert all('smile' not in r for r in run(VOL_URL,b'DATE,OPEN\n12/28/2026,12')['checks'])
    assert run('https')['basis']=='unavailable'
    a,b=run('/KXINX/')['checks']
    assert all(r['observed']==0 and 'bid' not in r and r['market']==.29 for r in (a,b))


def test_pagination():
    pages={'url?x':dict(trades=[1],cursor='a/b'),'url?x&cursor=a%2Fb':dict(trades=[2])}
    assert trades_in_window(lambda u:json.dumps(pages[u]),'url?x')==[1,2]


def test_missing_prior_index_does_not_reuse_old_method():
    former=run()
    for r in former['checks']:
        del r['priorVix']
    new=run(VOL_URL,b'DATE,OPEN,CLOSE\n12/29/2026,7.71,10.46')
    for r in retain_opening(former,new)['checks']:
        assert 'smile' not in r and 'Prior VIX1D' in r['smileIssue']
        assert r['market']==.29
