from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from hosted import market


def test_basis_and_age():
    now = datetime.now(timezone.utc)
    calls = pd.DataFrame(
        [
            dict(strike=k, bid=b, ask=a, lastTradeDate=now - timedelta(days=age), lastPrice=2)
            for k, b, a, age in [(101, 2, 3, 1), (102, 0, 0, 2), (103, 0, 0, 6), (104, 3, 1, 1)]
        ]
    )
    rows = market.extract(
        SimpleNamespace(calls=calls, puts=pd.DataFrame()), 30, "test", 100, 0.03, 0.01, now
    )
    assert [(x["basis"], x["premium"]) for x in rows] == [("Mid", 2.5), ("Last trade", 2)]
    assert all(x["iv_mid"] > 0 for x in rows)


def test_spot_only(monkeypatch):
    meta = dict(
        currency="USD",
        symbol="NVDA",
        regularMarketPrice=111,
        regularMarketTime=datetime.now(timezone.utc),
        trailingAnnualDividendYield=0.012,
    )
    stock = SimpleNamespace(options=[], history=lambda **kw: None, history_metadata=meta)
    monkeypatch.setattr(market.yf, "Ticker", lambda s: stock)
    monkeypatch.setattr(market, "treasury", lambda: None)
    result = market.load("NVDA")
    assert result["spot"] == 111 and result["dividend"] == 0.012
    assert result["rows"] == [] and result["rates"] == {} and result["warnings"]
    with pytest.raises(ValueError):
        market.load("AMZN")
    meta["regularMarketTime"] -= timedelta(days=10)
    with pytest.raises(ValueError):
        market.load("NVDA")


def test_invalid_symbol():
    with pytest.raises(HTTPException) as exc:
        market.market("123")
    assert exc.value.status_code == 422


def test_market_inputs_reach_models():
    from fastapi.testclient import TestClient

    from hosted.app import app

    client = TestClient(app)
    call = client.get("/price?kind=european").json()
    adjusted = client.get("/price?kind=european&dividend=3").json()
    assert adjusted["price"] < call["price"]
    assert abs(adjusted["tree"] - adjusted["price"]) < 0.01
    basket = client.get("/price?kind=basket&spot=120&spot_b=140").json()
    assert basket["stats"]["Basket spot"] == 130
