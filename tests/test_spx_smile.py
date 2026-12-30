import json
from datetime import date
from pathlib import Path
import pytest
from hosted.spx_smile import (archived, black, fit, opening_smile, prior_mark, WINGS, Smile)


def test_digital_derivative_includes_skew():
    from math import log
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
    assert opening_smile(s,f,10,13).coef[0]<opening_smile(s,f,10,16).coef[0]
    with pytest.raises(ValueError):
        fit(f,marks[:-1],1)


def test_reference_recovery():
    def read(price,delta,day):
        html=f'SPXW261229C07420000<span class="cx-pb-time">Dec {day}, 2026</span><span title="Last Price">{price}</span><span title="Change Amount">({delta})</span>'
        return prior_mark(html.encode(),date(2026,12,29),date(2026,12,28),'c',7420)
    assert read(.05,-18.41,29)==read(18.46,0,28)==read(1,-17.46,29)==18.46
    with pytest.raises(ValueError):
        read(10,1,24)


def test_no_binary_calibration():
    history=json.loads((Path(__file__).parents[1]/'hosted/matched_history.json').read_text())
    archived(history)
    rows=[r for x in history for r in x['ranges'] if 'smile' in r]
    expected=[r['smile'] for r in rows]
    assert len(rows)==8
    for row in rows:
        row.update(price=.9,market=.1,bid=.08,ask=.11)
    archived(history)
    assert [r['smile'] for r in rows]==expected
