import json
from copy import deepcopy
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from hosted import daily, eod, feed, public_sources
from hosted.app import app


@pytest.fixture
def snap():
    return json.loads(feed.seed.read_text())


def test_previous_session():
    assert str(eod.session_date(datetime.fromisoformat('2026-12-29T09:47:00-05:00')))=='2026-12-28'
    assert str(eod.session_date(datetime.fromisoformat('2026-12-28T12:47:00-05:00')))=='2026-12-24'


def test_same_session_fallback(tmp_path,snap):
    p=tmp_path/'snapshot.json'
    p.write_text(json.dumps(snap))
    eod.publish(p,datetime.fromisoformat(snap['date']).date(),external=False)
    got=feed.validate(json.loads(p.read_text()))
    # Different math libraries can change the final digits of recomputed prices.
    expected = deepcopy(snap['comparisons'])
    for row in expected.values():
        if row['price'] is not None:
            row['price'] = pytest.approx(row['price'], rel=0, abs=1e-12)
    assert got['comparisons'] == expected
    before=p.read_bytes()
    eod.publish(p,datetime.fromisoformat(snap['date']).date(),external=False)
    assert p.read_bytes()==before


def test_no_rollover_of_quotes(tmp_path,snap,monkeypatch):
    p=tmp_path/'snapshot.json'
    p.write_text(json.dumps(snap))
    old=p.read_bytes()
    # Advance the test clock past the simulated session. Production rejects same-day data.
    class NextDay(datetime):
        @classmethod
        def now(cls,tz=None):return cls(2026,12,30,12,tzinfo=tz)
    monkeypatch.setattr(feed,'datetime',NextDay)
    day=datetime.fromisoformat('2026-12-29').date()
    def fail(*a):raise ValueError('missing book')
    monkeypatch.setattr(eod,'build',fail)
    with pytest.raises(ValueError):
        eod.publish(p, day, external=False)
    assert old==p.read_bytes()
    modified=deepcopy(snap)
    modified['date']=str(day)
    for b in modified['books'].values():
        b['asof']=str(day)
        for row in b["rows"]:
            row["days"] -= 1
    monkeypatch.setattr(eod,'build',lambda d:modified)
    eod.publish(p,day,external=False)
    rows=feed.validate(json.loads(p.read_text()))['comparisons']
    assert all(x['date']==str(day) for x in rows.values())
    assert rows['asian']['market'] is None and rows['european']['basis']=='proxy'


def test_target_mutation(snap):
    b=snap['books']['SPY']
    t,_,_=daily.select(b,'put')
    original=daily.vanilla(b,True)
    t.update(bid=1,ask=2,iv_mid=.99,fit=.98)
    changed=daily.vanilla(b,True)
    assert original['market']!=changed['market']
    assert original['price']==changed['price']


def test_match_dates(snap):
    snap['comparisons']['american']['date']='2026-12-01'
    with pytest.raises(ValueError):
        feed.validate(snap)
    with pytest.raises(ValueError):
        public_sources.hk_quotes(b"DATE: 25 DEC 2026", "2026-12-28")
    with pytest.raises(ValueError):
        public_sources.close(b"DATE,CLOSE\n12/23/2026,14", "2026-12-28")


def test_api(monkeypatch,snap):
    monkeypatch.setattr(feed,'latest',lambda:(snap,True))
    with TestClient(app) as c:
        x=c.get('/api/comparisons').json()
        m=c.get('/market/SPY').json()
        assert x['rows']==m['comparisons']
        assert x['date']==m['asof'] and x['refresh_failed']
        assert len(x['rows'])==9
        assert x['rows']['barrier']['skip']


def test_source_isolation(snap):
    rows=deepcopy(snap['comparisons'])
    def fail(url):raise TimeoutError('offline')
    public_sources.enrich(rows,snap['date'],snap['books'],fail)
    assert rows.pop('digital')['basis']=='unavailable'
    assert rows=={k:v for k,v in snap['comparisons'].items() if k!='digital'}


def test_nse_target_is_held_out():
    from io import BytesIO
    from zipfile import ZipFile
    def book(mark):
        buf=BytesIO()
        header='TckrSymb,FinInstrmTp,TradDt,BizDt,FininstrmActlXpryDt,TtlTradgVol,ClsPric,StrkPric,OptnTp,UndrlygPric,FinInstrmNm'
        lines=[header]
        for k in [98,99,100,101,102]:
            for side in ('CE','PE'):
                c={98:4,99:3.25,100:mark,101:2.25,102:2}[k]
                val=c if side=='CE' else c+k-100
                lines.append(f'NIFTY,IDO,2026-12-28,2026-12-28,2027-01-25,100,{val},{k},{side},100,TEST')
        with ZipFile(buf, "w") as z:
            z.writestr("daily.csv", "\n".join(lines))
        return public_sources.nifty('2026-12-28',lambda _:buf.getvalue())['european']
    a,b=book(2.7),book(4.2)
    assert a['price']==b['price'] and a['market']!=b['market']


def test_hk_daily_close_and_contract_identity():
    body = (
        b"DATE: 28 DEC 2026\nPRV.CLO./\n 13020 CITENCT@EC2707B  HKD 0.022 "
        b"0.020 0.021 7,450,000\n  0.020 0.019 0.020 154,550\n"
    )
    parser=public_sources.hk_quotes(body,'2026-12-28')
    assert parser('13020','CITENCT@EC2707B')==.020
    with pytest.raises(ValueError):
        parser("13020", "OTHER")
