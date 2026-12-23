"""Deterministic, network-free checks for the product API adapters."""

import json
import math

import pandas as pd
import pytest
from pydantic import ValidationError

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.asian import AsianOption
from derivpricing.instruments.equity.digital import DigitalOption
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.models.black_scholes import BlackScholesModel

from . import american, asian, digital

SPOT = 100.0
RATE = 0.04
YIELD = 0.01
VOL = 0.25
DAYS = 30


def _snapshot():
    rows = []
    for strike in (80.0, 90.0, 100.0, 110.0, 120.0):
        time = DAYS / 365
        model = BlackScholesModel(
            SPOT, strike, RATE, VOL, time, dividend_yield=YIELD
        )
        for option_type, price in (
            ("call", model.BSM_call()),
            ("put", model.BSM_put()),
        ):
            rows.append(
                {
                    "days": DAYS,
                    "strike": strike,
                    "option_type": option_type,
                    "mid": price,
                    "bid": price - 0.05,
                    "ask": price + 0.05,
                    "expiry": pd.Timestamp("2030-01-01"),
                }
            )
    return MarketSnapshot(
        "TEST",
        spot=SPOT,
        option_chain=pd.DataFrame(rows),
        rate_curve={"1M": RATE, "1Y": RATE},
        dividend_yield=YIELD,
        as_of="2026-12-20",
    )


def _assert_json_finite(result):
    json.dumps(result, allow_nan=False)
    assert result["chart"]
    assert result["curve"]["0.0"] == result["chart"]


def test_american_adapter_uses_source_binomial_and_market_overrides():
    snap = _snapshot()
    ticket = american.Ticket(
        ticker="TEST",
        strike=100,
        days=DAYS,
        option_type="put",
        engine="binomial",
        vol_model="manual",
        overrides={"spot": 102, "rate": 0.03, "dividend_yield": 0.02, "vol": 0.22},
        numerical={"steps": 40},
    )

    result = american.analyse(ticket, snap)
    expected = AmericanOption(100, DAYS, "put").price_binomial(
        102, 0.03, 0.22, 40, 0.02
    )

    assert result["price"] == pytest.approx(expected, abs=1e-12)
    assert result["inputs"] == {
        "spot": 102,
        "rate": 0.03,
        "vol": 0.22,
        "dividend_yield": 0.02,
    }
    assert result["sources"]["spot"]["source"] == "manual_override"
    assert result["early_exercise_premium"] >= -1e-8
    _assert_json_finite(result)


def test_digital_adapter_uses_source_bsm_and_chart():
    ticket = digital.Ticket(
        ticker="TEST",
        strike=100,
        days=DAYS,
        option_type="call",
        payout_type="cash",
        payout=10,
        manual={
            "spot": SPOT,
            "rate": RATE,
            "dividend_yield": YIELD,
            "vol": VOL,
        },
    )
    trade = DigitalOption(100, DAYS, "call", "cash", 10)

    result = digital.analyse(ticket, None)

    assert result["price"] == pytest.approx(
        trade.price_bsm(SPOT, RATE, VOL, YIELD), abs=1e-12
    )
    assert result["payout_type"] == "cash"
    assert result["greeks"]["delta"] > 0
    assert result["intrinsic"] == 0.0
    _assert_json_finite(result)


def test_geometric_asian_adapter_uses_source_analytic_price():
    ticket = asian.Ticket(
        ticker="TEST",
        strike=100,
        days=DAYS,
        option_type="call",
        average="geometric",
        engine="analytic",
        fixing_days=(10, 20, 30),
        manual={
            "spot": SPOT,
            "rate": RATE,
            "dividend_yield": YIELD,
            "vol": VOL,
        },
    )
    trade = AsianOption(
        100, DAYS, "call", "geometric", (10, 20, 30), ()
    )

    result = asian.analyse(ticket, None)

    assert result["price"] == pytest.approx(
        trade.price_geometric(SPOT, RATE, VOL, YIELD), abs=1e-12
    )
    assert result["fixing_days"] == [10, 20, 30]
    assert result["standard_error"] is None
    _assert_json_finite(result)


def test_product_specific_request_validation():
    with pytest.raises(ValidationError, match="spread width"):
        digital.Ticket(
            ticker="TEST",
            strike=100,
            days=DAYS,
            option_type="call",
            engine="spread",
            width=200,
        )
    with pytest.raises(ValidationError, match="increase strictly"):
        asian.Ticket(
            ticker="TEST",
            strike=100,
            days=DAYS,
            option_type="put",
            fixing_days=(20, 10),
        )
    with pytest.raises(ValidationError, match="require Monte Carlo"):
        asian.Ticket(
            ticker="TEST",
            strike=100,
            days=DAYS,
            option_type="put",
            average="arithmetic",
            engine="analytic",
        )


def test_asian_mc_is_seed_deterministic():
    ticket = asian.Ticket(
        ticker="TEST",
        strike=100,
        days=DAYS,
        option_type="put",
        average="arithmetic",
        fixing_days=(10, 20, 30),
        numerical={"paths": 2000, "seed": 7},
        manual={
            "spot": SPOT,
            "rate": RATE,
            "dividend_yield": YIELD,
            "vol": VOL,
        },
    )

    first = asian.analyse(ticket, None)
    second = asian.analyse(ticket, None)

    assert first["price"] == second["price"]
    assert first["standard_error"] == second["standard_error"]
    assert all(math.isfinite(row["value"]) for row in first["chart"])

