"""Portfolio API tests with deterministic, network-free market snapshots."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from . import app as app_module
from .portfolio_service import PortfolioService, product_ticket_to_trade


class FakeSnapshot:
    ticker = "TEST"

    def __init__(self, ticker="TEST"):
        self.ticker = ticker
        self.spot = 100.0
        self.as_of = "2026-01-15"
        self.resolved_market_inputs = {}

    def get_rate_with_source(self, days):
        del days
        return 0.04, "fake"

    def get_dividend_yield_with_source(self, days):
        del days
        return 0.01, "fake"

    def get_iv(self, strike, days, model="svi", option_type=None):
        del strike, days, model, option_type
        return 0.20


@pytest.fixture
def client(tmp_path, monkeypatch):
    snapshots = {}

    def load(ticker):
        snapshots[ticker] = snapshots.get(ticker, 0) + 1
        return FakeSnapshot(ticker)

    service = PortfolioService(
        tmp_path / "portfolio-api.sqlite3",
        market_factory=load,
    )
    monkeypatch.setattr(app_module, "portfolio_service", service)
    return TestClient(app_module.app), snapshots


def _create(client, name="Macro hedge"):
    response = client.post(
        "/api/portfolios",
        json={"name": name, "currency": "USD", "metadata": {"owner": "desk"}},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_portfolio_crud_listing_and_duplicate(client):
    http, _ = client
    created = _create(http)
    portfolio_id = created["portfolio_id"]

    listing = http.get("/api/portfolios")
    assert listing.status_code == 200
    assert listing.json()[0]["summary"] == {
        "trade_count": 0,
        "open_trade_count": 0,
        "position_count": 0,
    }

    renamed = http.patch(
        f"/api/portfolios/{portfolio_id}",
        json={"name": "Macro hedge updated"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Macro hedge updated"

    duplicate = http.post(
        f"/api/portfolios/{portfolio_id}/duplicate",
        json={"name": "Macro hedge copy"},
    )
    assert duplicate.status_code == 201
    assert duplicate.json()["portfolio_id"] != portfolio_id
    assert duplicate.json()["metadata"]["duplicated_from"] == portfolio_id

    deleted = http.delete(f"/api/portfolios/{portfolio_id}")
    assert deleted.status_code == 204
    assert http.get(f"/api/portfolios/{portfolio_id}").status_code == 404


def test_add_product_ticket_uses_generic_conversion_and_fake_snapshot(client):
    http, snapshot_loads = client
    portfolio = _create(http)
    portfolio_id = portfolio["portfolio_id"]
    ticket = {
        "ticker": "TEST",
        "instrument": "european",
        "strike": 100,
        "days": 30,
        "option_type": "call",
        "engine": "bsm",
        "vol_model": "manual",
        "manual": {
            "spot": 100,
            "rate": 0.04,
            "dividend_yield": 0.01,
            "vol": 0.20,
        },
        "contracts": 2,
        "multiplier": 100,
        "entry_premium": 3.5,
        "position": "short",
    }

    response = http.post(
        f"/api/portfolios/{portfolio_id}/trades/from-product-ticket",
        json={"product_id": "european", "ticket": ticket},
    )
    assert response.status_code == 201, response.text
    trade = response.json()
    assert trade["instrument"] == "european"
    assert trade["quantity"] == 2
    assert trade["side"] == "short"
    assert trade["entry_price"] == 3.5
    assert trade["terms"]["strike"] == 100
    assert trade["pricing"]["manual"]["vol"] == 0.20

    valuation = http.get(f"/api/portfolios/{portfolio_id}/valuation")
    assert valuation.status_code == 200, valuation.text
    assert valuation.json()["total"] < 0
    assert snapshot_loads == {"TEST": 1}

    market_ticket = {
        **ticket,
        "vol_model": "market_iv",
        "manual": None,
    }
    http.post(
        f"/api/portfolios/{portfolio_id}/add-from-product",
        json={"product": "european", "ticket": market_ticket},
    )
    market_valuation = http.get(
        f"/api/portfolios/{portfolio_id}/valuation"
    )
    assert market_valuation.status_code == 200, market_valuation.text
    assert snapshot_loads["TEST"] == 2


@pytest.mark.parametrize(
    ("product_id", "ticket"),
    [
        (
            "european",
            {"ticker": "TEST", "strike": 100, "days": 30, "option_type": "call"},
        ),
        (
            "american",
            {"ticker": "TEST", "strike": 100, "days": 30, "option_type": "put"},
        ),
        (
            "digital",
            {
                "ticker": "TEST",
                "strike": 100,
                "days": 30,
                "option_type": "call",
                "payout_type": "cash",
                "payout": 10,
            },
        ),
        (
            "asian",
            {
                "ticker": "TEST",
                "strike": 100,
                "days": 30,
                "option_type": "call",
                "average": "geometric",
                "engine": "analytic",
                "fixing_days": [10, 20, 30],
            },
        ),
        (
            "barrier",
            {
                "ticker": "TEST",
                "strike": 100,
                "days": 30,
                "option_type": "put",
                "barrier": 80,
            },
        ),
        (
            "lookback",
            {
                "ticker": "TEST",
                "strike": 100,
                "days": 30,
                "option_type": "call",
            },
        ),
        (
            "basket",
            {
                "tickers": ["AAA", "BBB"],
                "strike": 100,
                "days": 30,
                "option_type": "call",
                "weights": [0.5, 0.5],
                "average": "geometric",
            },
        ),
        (
            "variance",
            {
                "ticker": "TEST",
                "strike_vol": 0.2,
                "days": 30,
                "observations": 20,
            },
        ),
        (
            "autocallable",
            {
                "tickers": ["AAA", "BBB"],
                "initial_spots": [100, 100],
                "observation_days": [30, 60],
                "coupon": 0.02,
                "notional": 1000,
            },
        ),
        (
            "convertible",
            {
                "ticker": "TEST",
                "face": 1000,
                "days": 365,
                "coupon_rate": 0.02,
                "conversion_ratio": 5,
                "spread": 0.01,
            },
        ),
    ],
)
def test_product_ticket_conversion_supports_every_registered_product(
    product_id, ticket
):
    trade = product_ticket_to_trade(product_id, ticket)

    assert trade.instrument == (
        "variance_swap" if product_id == "variance" else product_id
    )
    assert trade.terms
    assert trade.metadata["product_id"] == product_id


def test_trade_lifecycle_close_and_portfolio_close(client):
    http, _ = client
    portfolio_id = _create(http)["portfolio_id"]
    trade_response = http.post(
        f"/api/portfolios/{portfolio_id}/trades",
        json={
            "instrument": "cash",
            "quantity": 5,
            "side": "long",
            "terms": {"unit_value": 10},
        },
    )
    assert trade_response.status_code == 201, trade_response.text
    trade_id = trade_response.json()["trade_id"]

    amended = http.patch(
        f"/api/portfolios/{portfolio_id}/trades/{trade_id}",
        json={"quantity": 6},
    )
    assert amended.status_code == 200
    assert amended.json()["quantity"] == 6

    partial = http.post(
        f"/api/portfolios/{portfolio_id}/trades/{trade_id}/close",
        json={"quantity": 2},
    )
    assert partial.status_code == 200
    assert partial.json()["quantity"] == 4
    assert partial.json()["status"] == "open"

    closed = http.post(f"/api/portfolios/{portfolio_id}/close")
    assert closed.status_code == 200
    assert all(trade["status"] == "closed" for trade in closed.json()["trades"])

    deleted = http.delete(
        f"/api/portfolios/{portfolio_id}/trades/{trade_id}"
    )
    assert deleted.status_code == 204
    assert http.get(f"/api/portfolios/{portfolio_id}/trades").json() == []


def test_import_export_round_trips_json_and_csv(client):
    http, _ = client
    portfolio = _create(http, name="Export me")
    portfolio_id = portfolio["portfolio_id"]
    added = http.post(
        f"/api/portfolios/{portfolio_id}/trades",
        json={
            "instrument": "cash",
            "quantity": 25,
            "terms": {"unit_value": 1},
            "metadata": {"source": "test"},
        },
    )
    assert added.status_code == 201

    exported_json = http.get(
        f"/api/portfolios/{portfolio_id}/export?format=json"
    )
    assert exported_json.status_code == 200
    assert json.loads(exported_json.text)["portfolio_id"] == portfolio_id

    imported_json = http.post(
        "/api/portfolios/import?format=json&name=Imported%20JSON",
        content=exported_json.content,
        headers={"content-type": "application/json"},
    )
    assert imported_json.status_code == 201, imported_json.text
    assert imported_json.json()[0]["name"] == "Imported JSON"

    exported_csv = http.get(
        f"/api/portfolios/{portfolio_id}/export?format=csv"
    )
    imported_csv = http.post(
        "/api/portfolios/import?format=csv&name=Imported%20CSV",
        content=exported_csv.content,
        headers={"content-type": "text/csv"},
    )
    assert imported_csv.status_code == 201, imported_csv.text
    csv_portfolio = imported_csv.json()[0]
    assert csv_portfolio["trades"][0]["instrument"] == "cash"
    assert csv_portfolio["trades"][0]["quantity"] == 25



def test_daily_trade_book(client):
    client, _ = client
    header = "trade_id,instrument,ticker,side,quantity,multiplier,option_type,strike,days"
    row = "X,european,TEST,long,2,100,call,100,30"

    def upload(data):
        return client.post("/api/pnl/trades", json={"csv": header + "\n" + data})

    before = len(client.get("/api/portfolios").json())
    for bad in ("", row + "\n" + row, row.replace(",100,30", ",-1,30"), row + ",extra"):
        assert upload(bad).status_code == 422
    assert len(client.get("/api/portfolios").json()) == before
    result = upload(row)
    assert result.status_code == 201, result.text
    assert result.json()["portfolio_id"] != upload(row).json()["portfolio_id"]


def test_pricing_and_volatility_share_snapshot_service():
    from .european import _snapshot_service
    from .volatility.api import volatility_snapshots

    assert volatility_snapshots is _snapshot_service
