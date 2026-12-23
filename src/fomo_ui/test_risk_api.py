"""Network-free Risk Analytics API coverage."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from . import app as app_module
from .portfolio_service import PortfolioService


class RiskSnapshot:
    def __init__(self, ticker: str) -> None:
        self.ticker = ticker
        self.spot = 100.0
        self.rate = 0.03
        self.dividend_yield = 0.01
        self.as_of = "2026-01-15"
        self.data_sources = {"spot": "risk-test"}
        self.resolved_market_inputs = {}

    def get_rate(self, days):
        del days
        return self.rate

    def get_rate_with_source(self, days):
        del days
        return self.rate, "risk-test"

    def get_dividend_yield(self, days):
        del days
        return self.dividend_yield

    def get_dividend_yield_with_source(self, days):
        del days
        return self.dividend_yield, "risk-test"

    def get_iv(self, *args, **kwargs):
        del args, kwargs
        return 0.2


@pytest.fixture
def risk_client(tmp_path, monkeypatch):
    service = PortfolioService(
        tmp_path / "risk-api.sqlite3",
        market_factory=RiskSnapshot,
    )
    monkeypatch.setattr(app_module, "portfolio_service", service)
    http = TestClient(app_module.app)
    created = http.post(
        "/api/portfolios",
        json={"name": "Delta book", "currency": "USD"},
    )
    assert created.status_code == 201
    portfolio_id = created.json()["portfolio_id"]
    added = http.post(
        f"/api/portfolios/{portfolio_id}/trades",
        json={
            "instrument": "equity",
            "ticker": "ABC",
            "quantity": 2,
            "side": "long",
            "pricing": {},
        },
    )
    assert added.status_code == 201
    return http, portfolio_id


def test_risk_overview_and_greeks_use_portfolio_valuation(risk_client):
    http, portfolio_id = risk_client

    listing = http.get("/api/risk/portfolios")
    assert listing.status_code == 200
    assert listing.json()[0]["portfolio_id"] == portfolio_id

    overview = http.get(f"/api/risk/{portfolio_id}/overview")
    assert overview.status_code == 200, overview.text
    payload = overview.json()
    assert payload["valuation"]["total"] == pytest.approx(200.0)
    assert payload["concentration"]["weights"] == {"ABC": 1.0}
    assert "historical_returns" in payload["availability"]
    assert payload["availability"]["credit spread"]["available"] is False

    greeks = http.get(f"/api/risk/{portfolio_id}/greeks")
    assert greeks.status_code == 200, greeks.text
    assert greeks.json()["greeks"]["delta"]["ABC"] == pytest.approx(2.0)
    assert greeks.json()["greeks"]["vega"]["ABC"] == pytest.approx(0.0, abs=1e-8)


def test_scenario_heatmap_volatility_and_concentration(risk_client):
    http, portfolio_id = risk_client

    scenarios = http.post(
        f"/api/risk/{portfolio_id}/scenarios",
        json={"spot_shocks": [-0.1, 0, 0.1], "vol_shocks": [-0.02, 0]},
    )
    assert scenarios.status_code == 200, scenarios.text
    payload = scenarios.json()
    assert len(payload["pnl_matrix"]) == 2
    assert len(payload["pnl_matrix"][0]) == 3
    assert payload["pnl_matrix"][1] == pytest.approx([-20.0, 0.0, 20.0])

    volatility = http.get(f"/api/risk/{portfolio_id}/volatility")
    assert volatility.status_code == 200, volatility.text
    assert volatility.json()["current_volatility"]["ABC"]["volatility"] == 0.2
    assert volatility.json()["availability"]["correlation"]["available"] is False

    concentration = http.get(f"/api/risk/{portfolio_id}/concentration")
    assert concentration.status_code == 200, concentration.text
    assert concentration.json()["metrics"]["effective_names"] == pytest.approx(1.0)


def test_var_historical_stress_and_hedge_optimizer(risk_client):
    http, portfolio_id = risk_client

    var_response = http.post(
        f"/api/risk/{portfolio_id}/var",
        json={
            "volatilities": {"ABC": 0.2},
            "horizon_days": 1,
            "samples": 80,
            "seed": 4,
        },
    )
    assert var_response.status_code == 200, var_response.text
    metrics = var_response.json()["metrics"]
    assert metrics["expected_shortfall"] >= metrics["var"]
    assert len(var_response.json()["losses"]) == 80

    historical = http.post(
        f"/api/risk/{portfolio_id}/historical-stress",
        json={"returns": [-0.1, 0.02, -0.05], "worst": 1},
    )
    assert historical.status_code == 200, historical.text
    assert historical.json()["rows"][0]["loss"] == pytest.approx(20.0)

    optimizer = http.post(f"/api/risk/{portfolio_id}/optimizer", json={})
    assert optimizer.status_code == 200, optimizer.text
    result = optimizer.json()
    assert result["success"] is True
    assert result["quantities"][0] == pytest.approx(-2.0, abs=1e-6)
    assert result["residual"][0] == pytest.approx(0.0, abs=1e-6)


def test_risk_endpoints_clearly_mark_missing_external_data(risk_client):
    http, portfolio_id = risk_client

    historical = http.post(
        f"/api/risk/{portfolio_id}/historical-stress",
        json={},
    )
    assert historical.status_code == 200
    assert historical.json()["available"] is False
    assert "historical return observations" in historical.json()["reason"].lower()

    backtest = http.post(f"/api/risk/{portfolio_id}/backtest", json={})
    assert backtest.status_code == 200
    assert backtest.json()["available"] is False
    assert "realized_pnl" in backtest.json()["unavailable_factors"]


def test_dynamic_hedging_returns_source_ledger_summary(risk_client):
    http, portfolio_id = risk_client

    response = http.post(
        f"/api/risk/{portfolio_id}/hedging",
        json={
            "horizon_days": 3,
            "paths": 8,
            "steps": 3,
            "transaction_cost_bps": 5,
            "seed": 2,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is True
    assert len(payload["terminal_pnl"]) == 8
    assert len(payload["terminal_spots"]) == 8
    assert payload["sources"]["volatility"] == "market implied volatility"
