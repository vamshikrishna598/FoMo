import json
from math import log
from pathlib import Path

import pytest

from hosted.calibration import remaining_strip, spx, spy
from hosted.market_session import SPX_PEERS, SPY_PEERS, asian, listed, records, variance

ROOT=Path(__file__).resolve().parents[1]/'hosted'


def test_market_session():
    rows=records()
    stored = json.loads(
        (ROOT / "public/comparisons.js")
        .read_text()
        .splitlines()[0]
        .removeprefix("const comparisons=")
        .removesuffix(";")
    )
    assert len(stored)==len(rows)==9
    assert 'convertible' not in stored
    for row in rows:
        saved=stored[row['kind']]
        assert saved['market']==row['market']
        assert row['price']==pytest.approx(saved['price'])
        assert row['sources']
    note,euro,american,asian,jan,low,barrier,basket,lookback=rows
    assert note['market']==pytest.approx((102.85+103.73)/2)
    assert note['scenarios']['Barrier previously touched'] < note['price']
    accrued=146.6035+10000*log(7393.40/7418.97)**2
    var=(13*13.37**2*9+8*15.43**2*30)/(17*21)
    assert jan['price']==pytest.approx((252*accrued+12*var)/125)
    assert low["market"]==.18 and low["skip"] and low["payout"]==1
    assert barrier["skip"] and basket["market"] is lookback["market"] is None
    assert asian["market"]==.02 and 0<asian["price"]<.03
    assert euro["bid"]<euro["price"]<euro["ask"]
    assert american["price"]==pytest.approx(13.91321,abs=.0001)


def test_changed_target_has_no_effect_on_price():
    original=[*listed(),asian()]
    changed=[*listed((49,50),(14.5,14.6)),asian(.022)]
    for base,bump in zip(original,changed):
        assert base['market']!=bump['market']
        assert base['diagnostic_iv']!=bump['diagnostic_iv']
        assert base['price']==bump['price']
        assert base['model_iv']==bump['model_iv']


def test_target_quotes_excluded_from_inputs():
    assert spx(SPX_PEERS+((7400,999,700),))[1:]==spx(SPX_PEERS)[1:]
    x=spy(SPY_PEERS+(('2026-12-31',800,900),))
    assert x[1:]==spy(SPY_PEERS)[1:]
    assert x[2]==.5


def test_strip():
    from derivpricing.instruments.equity import VarianceSwap
    f,k,p=VarianceSwap(0,17,12).flat_strip(7400,.04,.16,nodes=3001)
    rows=[(x,'call' if x>=f else 'put',a,a) for x,a in zip(k,p) if a>.000001]
    vol=remaining_strip(rows,f,.04)
    assert vol==pytest.approx(16,abs=.06)
    assert next(variance(vol))['price']>next(variance())['price']
    with pytest.raises(ValueError):
        remaining_strip(rows[:5], f, 0.04)
    with pytest.raises(ValueError):
        remaining_strip(rows + rows[:1], f, 0.04)
    with pytest.raises(ValueError):
        remaining_strip(rows + [(f + 5, "put", 1, 2)], f, 0.04)


def test_minute():
    from hosted.binary_quote import END, matched
    row=dict(end_period_ts=END,yes_bid={'close_dollars':'0.6000'},yes_ask={'close_dollars':'0.6200'})
    assert matched(dict(candlesticks=[row]))['ask']==.62
    assert not matched(dict(candlesticks=[row],ticker='other'))
    assert not matched(dict(candlesticks=[dict(row,end_period_ts=END+60)]))
    assert not matched(dict(candlesticks=[dict(row,yes_bid={'close_dollars':'.67'})]))


def test_hosted_routes_without_refresh(monkeypatch):
    import requests
    from fastapi.testclient import TestClient

    from hosted import feed
    from hosted.app import app
    def offline(*args, **kwargs):
        raise requests.ConnectionError()
    monkeypatch.setattr(requests,'get',offline)
    monkeypatch.setattr(feed,'next_check',0)
    monkeypatch.setattr(feed,'current',None)
    with pytest.raises(ValueError):
        feed.validate({'credit':'other provider'})
    with TestClient(app) as c:
        assert c.get('/healthz').json()['ready']
        assert c.get('/market/SPY?diagnostic=true').json()['refresh_failed']
        assert c.get('/market-validation/SPY').status_code==200
        assert c.get('/price?kind=european').status_code==200
        assert c.get('/price?kind=american').status_code==200
        assert c.get('/api/session/binary').json()=={'available':False}
        for kind in (
            "asian",
            "lookback",
            "american",
            "european",
            "digital",
            "autocallable",
            "variance",
            "basket",
            "barrier",
        ):
            assert c.get('/price?kind='+kind).status_code==200
        for url in ['/','/comparisons.js','/comparisons.css']:
            assert c.get(url).status_code==200
