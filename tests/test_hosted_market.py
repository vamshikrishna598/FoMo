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


@pytest.mark.parametrize(
    "status,payload,reason",
    [
        (401, {}, "unauthorized"),
        (403, {}, "forbidden"),
        (429, {}, "rate_limit"),
        (200, {"optionChain": {"result": []}}, "empty_result"),
        (
            200,
            {"finance": {"error": {"code": "Unauthorized", "description": "secret"}}},
            "unauthorized",
        ),
        (200, {}, "invalid_schema"),
    ],
)
def test_trace(status, payload, reason):
    from hosted.yahoo_trace import watch

    response = SimpleNamespace(status_code=status, json=lambda: payload)
    client = SimpleNamespace(get=lambda **kw: response)
    stock = SimpleNamespace(_data=client)
    events = []
    with watch(stock, events):
        assert stock._data.get(url="private") is response
    assert stock._data is client
    expected = {"http": status, "result": reason}
    if reason in ("unauthorized", "forbidden"):
        expected["reason"] = "unspecified"
    assert events == [expected]


def test_missing_embedded_quote(monkeypatch):
    expiry = (datetime.now(market.NY).date() + timedelta(days=30)).isoformat()
    meta = dict(
        currency="USD",
        symbol="NVDA",
        regularMarketPrice=100,
        regularMarketTime=datetime.now(timezone.utc),
    )
    calls = pd.DataFrame([dict(strike=101, bid=2, ask=2.1), dict(strike="bad")])
    chain = SimpleNamespace(calls=calls, puts=None, underlying={})
    stock = SimpleNamespace(
        options=[expiry],
        option_chain=lambda d: chain,
        history=lambda **kw: None,
        history_metadata=meta,
    )
    monkeypatch.setattr(market.yf, "Ticker", lambda s: stock)
    monkeypatch.setattr(market, "treasury", lambda: pd.DataFrame(index=[pd.Timestamp.now()]))
    monkeypatch.setattr(market, "interpolate_rate_curve", lambda t, d: (0.03,))
    result = market.load("NVDA")
    assert result["diagnostics"]["spot_source"] == "stock_history"
    assert result["diagnostics"]["filters"] == dict(contracts=2, eligible=1, priced=1, ivs=1)
    assert result["rows"][0]["basis"] == "Mid"


@pytest.mark.parametrize(
    "description,expected",
    [
        ("Invalid Crumb", "invalid_crumb"),
        ("Invalid Cookie", "invalid_cookie"),
        ("User is unable to access this feature", "feature_access_denied"),
        ("User is not logged in", "login_required"),
        ("private", "unspecified"),
    ],
)
def test_yahoo_redaction(description, expected):
    from hosted.yahoo_trace import watch

    payload = {
        "finance": {"error": {"code": "Unauthorized", "description": description + " private"}}
    }
    response = SimpleNamespace(status_code=401, json=lambda: payload)
    stock = SimpleNamespace(_data=SimpleNamespace(get=lambda **kw: response))
    events = []
    with watch(stock, events):
        assert stock._data.get(url="private") is response
    assert events == [dict(http=401, result="unauthorized", reason=expected)]


def test_html_rejection():
    from hosted.yahoo_trace import auth_reason

    def invalid():
        raise ValueError("private")

    assert auth_reason(SimpleNamespace(json=invalid)) == "non_json"
