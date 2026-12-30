import pytest

from hosted.pairs import hk_last, issuer_bulls, replicated_range, residual_call, variance_future
from hosted.replay_pairs import replay


def test_sales_boundaries():
    body = (
        '13020 ABC  < >[ 20-0.02 ]\n</font></pre><pre><font size="1">  < '
        '>\n13021 DEF < >[ 3-0.15 ]< >'
    )
    assert hk_last(body,'13020','ABC')==.02
    with pytest.raises(ValueError):
        hk_last(body.replace('20-0.02 ]',''),'13020','ABC')
    with pytest.raises(ValueError):
        hk_last(body,'13020','DEF')


def test_replication_bounds_and_carry():
    assert replicated_range((.48,.52),(.22,.25))==pytest.approx((.265,.23,.30))
    with pytest.raises(ValueError):
        replicated_range((.1,.09),(.11,.12))
    assert issuer_bulls(19.71,.120,.085)==pytest.approx((.045,.070))
    zero,rebated=residual_call(19.71,15.4,16,241,.62)
    assert zero < rebated < zero+.006
    assert variance_future(400,1,1,18,(9,20),(30,20))==pytest.approx(400)


def test_two_per_page_and_no_invented_mark():
    cases=replay()
    assert len(cases)==9
    for key,case in cases.items():
        assert len({x['name'] for x in case['rows']})==2
        for x in case['rows']:
            assert x['price']>0
            assert (x['market'] is None)==(key in {'basket','lookback','autocallable'})
    assert cases['digital']['rows'][0]['price']==pytest.approx(.3887804878)


def test_model_only_daily_pairs(monkeypatch):
    import json

    from hosted import daily, feed, public_sources
    snapshot=json.loads(feed.seed.read_text())
    monkeypatch.setattr(public_sources,'enrich',lambda *a:None)
    rows=daily.generate(snapshot,external=True)
    for key in ('lookback','basket','autocallable'):
        pair=rows[key]['checks']
        assert len(pair)==2 and all(t['market'] is None for t in pair)
        assert pair[0]['name']!=pair[1]['name']


def test_books_are_attached_after_pricing():
    from hosted.pairs import hk_book, record

    body = (
        "PRV.CLO./\n 13020 CITENCT@EC2707B  HKD 0.022 0.020 0.021 7,450,000\n "
        " 0.020 0.019 0.020 154,550\n"
    )

    def check(raw):
        return hk_book(record('13020',.0199,.02),raw,'13020','CITENCT@EC2707B','https://example.org')
    valid=check(body)
    crossed=check(body.replace('0.019','0.023'))
    assert (valid['bid'],valid['ask'])==(.019,.020)
    assert valid['price']==crossed['price']
    assert crossed['bookIssue']=='Invalid quote' and 'bid' not in crossed
    assert 'bid' not in check(body.replace('13020','13021'))
