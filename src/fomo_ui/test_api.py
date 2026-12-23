"""Run with python -m pytest fomo_ui/test_api.py from the project root."""
import math
from unittest.mock import patch

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient
from pytest import approx

from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel

from . import european
from .app import app

client = TestClient(app)
trade = dict(ticker="AMZN", strike=265, days=30, option_type="call")
inputs = dict(spot=264.38, rate=.0431, vol=.30, dividend_yield=0)


def price(**options):
    response = client.post("/api/european", json={**trade, **options})
    assert response.status_code == 200, response.text
    return response.json()


def test_local():
    assert client.get("/").status_code == 200
    with patch("fomo_ui.european.snapshot", side_effect=AssertionError):
        result = price(manual=inputs)
        assert result["price"] == approx(9.2225902453, abs=1e-6)
        assert result["quote"] is None
        assert abs(result["parity"]) < 1e-6
        assert result["stress"][2][2] == approx(0)
        assert result["greeks"]["delta"] == approx(.52271033, abs=1e-6)
        assert price(manual=inputs, option_type="put")["greeks"]["delta"] < 0


def test_exact_side_and_missing_quote():
    with patch("fomo_ui.european.snapshot") as load:
        snap = load.return_value = (load.mock_snapshot, "test")
        market = snap[0]
        market.spot, market.as_of = 264.38, "fixture"
        market.get_rate.return_value = .0431
        market.get_dividend_yield.return_value = 0
        market.get_iv.return_value = .30
        market.get_forward.return_value = 265.317
        market.vols_df = pd.DataFrame([dict(days=30, strike=265, option_type="call",
                                            bid=9, ask=9.5, iv_mid=.30)])
        result = price(vol_model="market_iv", selection_mode="manual")
        assert result["quote"] == [9,9.5]
        assert market.get_iv.call_count >= 1
        assert all(
            call.args[:2] == (265, 30)
            and call.kwargs == {"model": "market_iv", "option_type": "call"}
            for call in market.get_iv.call_args_list
        )
        assert result["price"] == approx(price(manual=inputs)["price"])
        assert price(option_type="put")["quote"] is None
        response = client.post(
            "/api/european",
            json={
                **trade,
                "option_type": "put",
                "vol_model": "market_iv",
                "selection_mode": "manual",
            },
        )
        assert response.status_code == 422


def test_invalid():
    for fields in (dict(days=0),dict(strike=-1),dict(manual={**inputs,"vol":0})):
        assert client.post("/api/european",json={**trade,**fields}).status_code == 422


def flat_chain(spot=264.38, rate=.0431, q=.02, vol=.30, days=30):
    time = days / 365
    forward = spot * math.exp((rate - q) * time)
    rows = []
    for strike in forward * np.array([.80, .90, 1.0, 1.10, 1.20]):
        side = "put" if strike < forward else "call"
        model = BlackScholesModel(
            spot,
            strike,
            rate,
            vol,
            time,
            dividend_yield=q,
        )
        mid = model.BSM_put() if side == "put" else model.BSM_call()
        rows.append(
            {
                "days": days,
                "strike": float(strike),
                "mid": mid,
                "bid": mid - .05,
                "ask": mid + .05,
                "option_type": side,
                "expiry": pd.Timestamp("2030-01-01"),
            }
        )
    return pd.DataFrame(rows)


def fixture_snapshot(q=.02):
    return MarketSnapshot(
        "TEST",
        spot=264.38,
        option_chain=flat_chain(q=q),
        rate_curve={"1M": .0431, "1Y": .0431},
        dividend_yield=q,
        as_of="2026-12-20",
    )


def test_snapshot_matches_identical_manual_inputs_with_nonzero_yield():
    market = fixture_snapshot()
    with patch("fomo_ui.european.snapshot", return_value=(market, "test-load")):
        result = price()
    manual = price(
        manual={
            "spot": result["inputs"]["spot"],
            "rate": result["inputs"]["rate"],
            "dividend_yield": result["inputs"]["dividend_yield"],
            "vol": result["inputs"]["vol"],
        }
    )

    assert result["price"] == approx(manual["price"], abs=1e-10)
    assert result["greeks"] == approx(manual["greeks"], abs=1e-10)
    assert result["sources"]["spot"]["source"] in {"override", "manual_override"}
    assert result["sources"]["dividend_yield"]["source"] == "manual_override"
    assert result["inputs"]["dividend_yield"] == .02
    assert result["warnings"]


def test_original_chain_supplies_side_when_cleaned_smile_omits_it():
    market = fixture_snapshot()
    strike = float(market.get_forward(30))
    side_rows = [
        {
            "days": 30,
            "strike": strike,
            "option_type": "put",
            "bid": 8.0,
            "ask": 8.5,
            "iv_mid": .30,
        }
    ]
    market.vols_df = pd.DataFrame(
        [
            {
                "days": 30,
                "strike": strike,
                "option_type": "call",
                "bid": 10.0,
                "ask": 10.5,
                "iv_mid": .30,
            }
        ]
    )
    market.option_chain = pd.DataFrame(side_rows)
    ticket = european.Ticket(
        ticker="TEST",
        strike=strike,
        days=30,
        option_type="put",
        vol_model="market_iv",
    )

    smile, quote = european.chain_rows(market, ticket, strike)
    assert quote["bid"] == 8.0
    assert quote["ask"] == 8.5
    assert smile == [[strike, "call", .30]]


def test_svi_failure_uses_disclosed_linear_fallback(monkeypatch):
    market = fixture_snapshot()
    original = market.get_iv

    def get_iv(strike, days, model="svi", option_type=None, **kwargs):
        if model == "svi":
            raise RuntimeError("SVI optimizer did not converge")
        return original(
            strike,
            days,
            model=model,
            option_type=option_type,
            **kwargs,
        )

    monkeypatch.setattr(market, "get_iv", get_iv)
    with patch("fomo_ui.european.snapshot", return_value=(market, "test-load")):
        response = client.post(
            "/api/european",
            json={**trade, "selection_mode": "manual"},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["model"] == "linear"
    assert any("SVI calibration unavailable" in item for item in result["warnings"])


def test_snapshot_cache_reuse_and_refresh(monkeypatch):
    from . import european as module

    class Snapshot:
        def __init__(self, symbol):
            self.symbol = symbol

    module._cache.clear()
    monkeypatch.setattr(module, "MarketSnapshot", Snapshot)
    monkeypatch.setattr(module, "monotonic", lambda: 100.0)
    first = module.snapshot("AMZN", False)
    second = module.snapshot("AMZN", False)
    refreshed = module.snapshot("AMZN", True)

    assert first[0] is second[0]
    assert refreshed[0] is not first[0]
    assert len(module._cache) == 1


def test_intentional_rate_extrapolation_warning_is_returned():
    market = fixture_snapshot()
    with patch("fomo_ui.european.snapshot", return_value=(market, "test-load")):
        result = price()
    assert any("extrapolated" in warning for warning in result["warnings"])


def test_contract_catalog_populates_expiries_and_sides():
    market = fixture_snapshot()
    with patch("fomo_ui.app.snapshot", return_value=(market, "test-load")):
        response = client.post(
            "/api/european/contracts",
            json={"ticker": "TEST", "refresh": False},
        )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["default_expiry"]["days"] == 30
    assert payload["contracts"]
    assert {"call", "put"} <= {
        row["side"] for row in payload["contracts"]
    }


def test_product_configuration_exposes_sp500_tickers():
    response = client.get("/api/products")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ticker_universe"] == "S&P 500"
    assert len(payload["tickers"]) >= 500
    assert "AAPL" in payload["tickers"]
    assert "AMZN" in payload["tickers"]
    assert "MSFT" in payload["tickers"]


def test_all_equity_products_are_enabled_with_product_fields():
    response = client.get("/api/products")
    assert response.status_code == 200
    products = response.json()["products"]
    assert len(products) == 10
    assert all(product["enabled"] for product in products)
    assert all(product["fields"] for product in products)


def test_generic_american_route_uses_manual_backend():
    with patch("fomo_ui.app.snapshot", side_effect=AssertionError):
        response = client.post(
            "/api/equity/american",
            json={
                "ticker": "AMZN",
                "instrument": "american",
                "strike": 265,
                "days": 30,
                "option_type": "call",
                "engine": "binomial",
                "vol_model": "manual",
                "manual": inputs,
                "numerical": {"steps": 100, "paths": 2000, "seed": 7},
            },
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["instrument"] == "american"
    assert result["price"] > 0
    assert result["early_exercise_premium"] >= -1e-8


def test_manual_zero_overrides_and_position_scaling():
    base = {
        **trade,
        "vol_model": "manual",
        "manual": inputs,
        "contracts": 2,
        "multiplier": 100,
        "entry_premium": 8.0,
        "position": "long",
    }
    long = client.post("/api/european", json=base)
    short = client.post(
        "/api/european",
        json={**base, "position": "short"},
    )
    assert long.status_code == short.status_code == 200
    long_result, short_result = long.json(), short.json()
    assert long_result["inputs"]["rate"] == .0431
    assert long_result["inputs"]["dividend_yield"] == 0.0
    assert long_result["position"]["position_pnl"] == approx(
        (long_result["price"] - 8.0) * 200
    )
    assert short_result["position"]["position_pnl"] == approx(
        -long_result["position"]["position_pnl"]
    )
    assert short_result["position_greeks"]["delta"] == approx(
        -long_result["position_greeks"]["delta"]
    )
    assert long_result["position"]["break_even"] == approx(273.0)
    assert long_result["position"]["maximum_profit_unlimited"]
    assert long_result["position"]["maximum_loss"] == approx(1600.0)


def test_custom_maturity_preserves_manual_input_precision():
    response = client.post(
        "/api/european",
        json={
            **trade,
            "contract_mode": "custom",
            "strike": 265.123456,
            "days": 45,
            "expiry": "2027-02-04",
            "manual": {
                "spot": 264.38123456,
                "rate": 0.04312345,
                "dividend_yield": 0.0,
                "vol": 0.30123456,
            },
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["inputs"]["spot"] == 264.38123456
    assert result["inputs"]["rate"] == 0.04312345
    assert result["inputs"]["dividend_yield"] == 0.0
    assert result["strike"] == 265.123456
    assert result["days"] == 45


def test_on_demand_diagnostics_expose_traceability_and_status():
    market = fixture_snapshot()
    with patch("fomo_ui.app.snapshot", return_value=(market, "test-load")):
        response = client.post(
            "/api/equity/european/diagnostics",
            json={
                **trade,
                "selection_mode": "manual",
                "engine": "bsm",
                "vol_model": "svi",
            },
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["market_trace"]
    assert "volatility_trace" in result
    assert result["status"]["market_data"] == "PASS"
    assert "selection" in result
    assert result["performance"]["pricing_ms"] >= 0


def test_engine_model_compatibility_is_enforced():
    with patch("fomo_ui.european.snapshot", return_value=(fixture_snapshot(), "test-load")):
        response = client.post(
            "/api/european",
            json={
                **trade,
                "engine": "bsm",
                "vol_model": "heston",
                "selection_mode": "manual",
            },
        )
    assert response.status_code == 422
    assert "does not support" in response.text


def test_comparison_reports_mc_standard_error_and_ci():
    market = fixture_snapshot()
    ticket = {
        **trade,
        "strike": 265,
        "vol_model": "svi",
        "numerical": {
            "paths": 2000,
            "steps": 50,
            "time_steps": 40,
            "space_steps": 100,
            "steps_per_day": 1,
            "seed": 7,
            "mc_method": "regular",
        },
    }
    with patch("fomo_ui.european.snapshot", return_value=(market, "test-load")):
        response = client.post(
            "/api/european/compare",
            json={"ticket": ticket, "tolerance": .02},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    regular = next(row for row in result["rows"] if row["name"] == "MC Regular")
    assert regular["standard_error"] is not None
    assert len(regular["ci95"]) == 2
    assert regular["runtime_ms"] >= 0
    assert {"failed", "ok", "review"} >= {row["status"] for row in result["rows"]}
