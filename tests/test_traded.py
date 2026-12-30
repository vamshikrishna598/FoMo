import json
from datetime import date

import pytest

from hosted import traded as t


def test_unadjusted_is_not_volume():
    data=b'cols:["t","o","h","l","c","v"],v:[["2026-12-29"],[1],[2],[1],[10],[54321]]'
    assert t.history(data)[date(2026,12,29)]==(10,10)
    adjusted=data.replace(b'"v"',b'"a","v"').replace(b'[54321]',b'[9],[54321]')
    assert t.history(adjusted)[date(2026,12,29)]==(10,9)


def test_holdouts_and_age():
    sample=json.loads(t.ARCHIVE.read_text())['basket']
    newer=dict(sample[0],day='2026-12-30')
    result=t.merge('basket','2026-12-30',[newer],sample)
    assert [x['day'] for x in result['rows']]==['2026-12-30','2026-12-29']
    assert t.merge('basket','2026-12-30',[],result['rows'])==result
    with pytest.raises(ValueError):
        t.merge('basket','2026-12-30',sample,[])
    with pytest.raises(ValueError):
        t.checked(dict(newer,market=0))


def test_print_required():
    def page(url):
        return (
            b'DJX270115C00505000 <span class="cx-pb-time">Dec 29, '
            b'2026</span><span title="Last Price">5.25</span><span '
            b'title="Volume">3</span>'
        )

    args=('djx',date(2027,1,15),'c',505,date(2026,12,29))
    assert t.opra(page,*args)['market']==5.25
    with pytest.raises(ValueError):
        t.opra(lambda url:page(url).replace(b'>3<',b'>0<'),*args)
    with pytest.raises(ValueError):
        t.opra(page,*args[:-1],date(2026,12,30))


def test_earlier_and_same_day_only():
    sample = (
        b"Stellantis 30/12/26 16.12.45 2,80 -0,60 CT 16.12.44 2,81 -0,40 CT 16.12.22 2,904 -0,21 CT"
    )
    assert t.spot_at(lambda _:sample,date(2026,12,30),'16:12:44')[:2]==(2.904,22)
    with pytest.raises(ValueError):
        t.spot_at(lambda _:sample,date(2026,12,29),'16:12:44')


def test_check_prior_redemption():
    with pytest.raises(ValueError,match='early redemption'):
        t.note_value(date(2027,4,2),dict.fromkeys(t.DATES,(3.1,3.1)),3,.03,.7,.5,.0165)


def test_notes_reject_reference():
    with pytest.raises(ValueError):
        t.tlx(
            b"Stellantis IT0005742439 Prezzo di riferimento 96,12",
            "IT0005742439",
            date(2026, 12, 30),
        )


def test_partial_outage_isolated(monkeypatch):
    from hosted import feed
    snap=json.loads(feed.seed.read_text())
    def offline(*args,**kwargs):
        raise TimeoutError('test')
    monkeypatch.setattr('subprocess.run',offline)
    t.update(snap,None)
    feed.validate(snap)
    assert snap['comparisons']['basket']['tradeStudy']['rows']==[]
    assert snap['comparisons']['basket']['tradeStudy']['session']==snap['date']


def test_feed_rejects_unmatched_basket():
    from hosted import feed
    snap=json.loads(feed.seed.read_text())
    snap['comparisons']['basket']['tradeStudy']={'rows':[],'session':'2026-12-30'}
    with pytest.raises(ValueError):
        feed.validate(snap)
