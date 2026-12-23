import json

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel

from .autocallable import AutocallTicket
from .autocallable import analyse as analyse_autocall
from .basket import BasketTicket
from .basket import analyse as analyse_basket
from .convertible_bond import ConvertibleTicket
from .convertible_bond import analyse as analyse_convertible
from .variance_swap import VarianceTicket
from .variance_swap import analyse as analyse_variance


def market(ticker="AAA", spot=100.0):
    rows = []
    for strike, side in ((spot * 0.9, "put"), (spot * 1.1, "call")):
        model = BlackScholesModel(
            stock=spot,
            strike=strike,
            rate=0.03,
            vol=0.25,
            time=30 / 365,
            dividend_yield=0.0,
        )
        mid = model.BSM_put() if side == "put" else model.BSM_call()
        rows.append(
            {
                "days": 30,
                "strike": strike,
                "mid": mid,
                "bid": mid * 0.98,
                "ask": mid * 1.02,
                "iv_mid": 0.25,
                "option_type": side,
                "expiry": pd.Timestamp("2030-01-01"),
            }
        )
    chain = pd.DataFrame(rows)
    return MarketSnapshot(
        ticker,
        spot=spot,
        option_chain=chain,
        rate_curve={"1M": 0.03, "1Y": 0.03},
        dividend_yield=0.0,
    )


def assert_json_finite(payload):
    json.dumps(payload, allow_nan=False)
    assert all(
        np.isfinite(value)
        for value in (
            payload["price"],
            payload["runtime_ms"],
            payload["standard_error"],
        )
    )


def test_basket_structured_result_has_market_overrides_and_correlation_source():
    snapshots = [market("AAA", 100), market("BBB", 200)]
    ticket = BasketTicket(
        tickers=("AAA", "BBB"),
        strike=150,
        days=30,
        option_type="call",
        weights=(0.6, 0.4),
        average="arithmetic",
        correlation=[[1.0, 0.35], [0.35, 1.0]],
        vol_model="manual",
        vols=(0.20, 0.25),
        overrides={"spot": (101.0, 199.0), "rate": 0.0, "dividend_yield": (0.0, 0.01)},
        numerical={"paths": 500, "seed": 7},
    )

    result = analyse_basket(ticket, snapshots)

    assert_json_finite(result)
    assert result["correlation"]["source"] == "manual_override"
    assert result["inputs"]["spots"] == [101.0, 199.0]
    assert result["sources"]["AAA"]["rate"]["source"] == "manual_override"
    assert result["analytics"]["pricing_method"] == "correlated_gbm_monte_carlo"
    assert result["result"]["paths"] == 500
    assert "limitations" in result


def test_basket_rejects_wrong_correlation_shape():
    ticket = {
        "tickers": ["AAA", "BBB"],
        "strike": 150,
        "days": 30,
        "option_type": "call",
        "vol_model": "manual",
        "vols": [0.2, 0.25],
        "correlation": [[1.0]],
        "numerical": {"paths": 100, "seed": 1},
    }
    with pytest.raises(ValueError, match="2x2|square|dimensions"):
        analyse_basket(ticket, [market("AAA"), market("BBB", 200)])


def test_variance_swap_reports_result_lifecycle_and_strip_coverage():
    ticket = VarianceTicket(
        ticker="AAA",
        strike_vol=0.25,
        days=30,
        observations=21,
        vol_model="manual",
        overrides={"vol": 0.30, "rate": 0.02, "dividend_yield": 0.0},
        numerical={"paths": 500, "seed": 9},
        observed_prices=(100.0, 101.0, 100.5),
        remaining_variance=0.09,
        remaining_days=27,
    )

    result = analyse_variance(ticket, market("AAA"))

    assert_json_finite(result)
    assert result["result"]["monte_carlo"] is not None
    assert result["lifecycle"]["observations_completed"] == 2
    assert result["lifecycle"]["remaining_observations"] == 19
    assert "mark_to_market" in result["lifecycle"]
    assert result["analytics"]["strip_coverage"]["coverage"] in {"complete", "limited", "missing"}
    assert "constant-volatility GBM" in " ".join(result["limitations"])


def test_autocall_reports_call_lifecycle_and_preserves_initial_fixings():
    ticket = AutocallTicket(
        tickers=("AAA", "BBB"),
        initial_spots=(100.0, 200.0),
        observation_days=(30, 60, 90),
        coupon=0.01,
        call_barrier=(1.0, 0.95),
        monitoring="observation",
        already_hit=True,
        missed_coupons=1,
        vol_model="manual",
        vols=(0.20, 0.25),
        overrides={"spot": (104.0, 198.0), "rate": 0.02},
        numerical={"paths": 500, "seed": 3},
        correlation=[[1.0, 0.4], [0.4, 1.0]],
    )

    result = analyse_autocall(ticket, [market("AAA"), market("BBB", 200)])

    assert_json_finite(result)
    assert result["contract"]["initial_spots"] == [100.0, 200.0]
    assert len(result["result"]["call_probabilities"]) == 2
    assert result["lifecycle"]["already_hit"] is True
    assert result["lifecycle"]["missed_coupons"] == 1
    assert result["analytics"]["fair_coupon"] is not None
    assert result["correlation"]["source"] == "manual_override"
    assert "historical barrier breaches" in " ".join(result["limitations"])


def test_convertible_requires_spread_and_returns_decomposition():
    with pytest.raises(ValidationError):
        ConvertibleTicket(
            ticker="AAA",
            face=1000,
            days=30,
            coupon_rate=0.0,
            conversion_ratio=5,
            vol_model="manual",
        )

    ticket = ConvertibleTicket(
        ticker="AAA",
        face=1000,
        days=30,
        coupon_rate=0.0,
        conversion_ratio=5,
        credit_spread=0.02,
        vol_model="manual",
        overrides={"vol": 0.30, "rate": 0.03, "dividend_yield": 0.0},
        steps=100,
    )
    result = analyse_convertible(ticket, market("AAA"))

    assert_json_finite(result)
    assert result["contract"]["credit_spread"] == 0.02
    assert result["analytics"]["cash_component"] >= 0
    assert result["analytics"]["equity_component"] >= 0
    assert result["analytics"]["conversion_price"] == 200
    assert result["result"]["steps"] == 100
    assert "mandatory" in " ".join(result["limitations"])
