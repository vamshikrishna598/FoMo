import json
from datetime import date
from pathlib import Path

import pytest

from hosted.spx_smile import WINGS, Smile, archived, black, fit, opening_smile, prior_mark


def test_digital_derivative_includes_skew():
    f=7400
    s=Smile(f,.999,(.005,-.12,2),7325,7475)
    def call(k):
        return s.discount*black(f,k,s.deviation(k),'c')
    def vertical(k):
        return (call(k-.01)-call(k+.01))/.02
    assert s.price(7375,7400)==pytest.approx(vertical(7375)-vertical(7400),abs=1e-7)
    assert s.price(7375,7425)==pytest.approx(s.price(7375,7400)+s.price(7400,7425))
    with pytest.raises(ValueError):
        s.price(7300,7400)


def test_flat_chain_and_open():
    f=7400
    w=.006
    marks=[black(f,f+offset,w,side) for side,offset in WINGS]
    s=fit(f,marks,1,0)
    assert s.deviation(7430)==pytest.approx(w)
    # Short sessions are already reflected in prior same-expiry premiums.
    for hour in (13,16):
        assert opening_smile(s,f,10,hour,10).coef==pytest.approx(s.coef)
        assert opening_smile(s,f,8,hour,10).coef[0]==pytest.approx(.8*w)
    with pytest.raises(ValueError):
        opening_smile(s,f,10,16,0)
    with pytest.raises(ValueError):
        fit(f,marks[:-1],1)


def test_reference_recovery():
    def read(price,delta,day):
        html = (
            f'SPXW261229C07420000<span class="cx-pb-time">Dec {day}, '
            f'2026</span><span title="Last Price">{price}</span><span '
            f'title="Change Amount">({delta})</span>'
        )
        return prior_mark(html.encode(),date(2026,12,29),date(2026,12,28),'c',7420)
    assert read(.05,-18.41,29)==read(18.46,0,28)==read(1,-17.46,29)==18.46
    with pytest.raises(ValueError):
        read(10,1,24)


def test_no_binary_calibration():
    history=json.loads((Path(__file__).parents[1]/'hosted/matched_history.json').read_text())
    archived(history)
    rows=[r for x in history for r in x['ranges'] if 'smile' in r]
    expected=[r['smile'] for r in rows]
    assert len(rows)==10
    for row in rows:
        row.update(price=.9,market=.1,bid=.08,ask=.11)
    archived(history)
    assert [r['smile'] for r in rows]==expected


def test_extra_wings_need_real_marks():
    from hosted.spx_smile import attach
    x=json.loads((Path(__file__).parents[1]/'hosted/spx_marks.json').read_text())['2026-12-23']
    rows=[dict(ticker='KXINX-26DEC23H1600-B7412')]
    args=(rows,'2026-12-23',date(2026,12,22),x['center'],x['marks'],x['spot'],x['vix1d'],16,x['prior_vix'])
    attach(*args)
    assert 'smile' not in rows[0]
    attach(*args,extra=x['extra'])
    assert rows[0]['smileCount']==11
    assert rows[0]['smile']==pytest.approx(.02098084)


def test_holiday_replay_uses_previous_session_close():
    obs=json.loads((Path(__file__).parents[1]/'hosted/spx_marks.json').read_text())
    x=obs['2026-12-28']
    assert x['previous']=='2026-12-24'
    assert x['prior_vix']==11.19
    h=[dict(day='2026-12-28',ranges=[dict(ticker='KXINX-26DEC28H1600-B7387')])]
    archived(h)
    assert h[0]['ranges'][0]['smile']==pytest.approx(.272397638)
