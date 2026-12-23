import warnings

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.marketdata.snapshot import MarketSnapshot


def synthetic_svi_engine(last_variance=0.05):
    engine = object.__new__(volEngine)
    engine.spot = 100.0
    engine.svi_params = pd.DataFrame(
        [
            {"days": 300, "a": 0.04, "b": 0.0, "rho": 0.0, "m": 0.0, "sigma": 0.1},
            {
                "days": 362,
                "a": last_variance,
                "b": 0.0,
                "rho": 0.0,
                "m": 0.0,
                "sigma": 0.1,
            },
        ]
    )
    rows = []
    for days in (300, 362):
        forward = engine.spot * np.exp(0.03 * days / 365)
        for log_moneyness in (-0.5, 0.0, 0.5):
            rows.append(
                {
                    "days": days,
                    "forward": forward,
                    "log_moneyness": log_moneyness,
                    "strike": forward * np.exp(log_moneyness),
                }
            )
    engine.vols_df = pd.DataFrame(rows)
    return engine


def target_forward(engine, days):
    quotes = engine.vols_df.groupby("days")["forward"].first()
    last_two = quotes.sort_index().tail(2)
    d1, d2 = last_two.index
    return float(
        np.exp(
            np.log(last_two.iloc[-1])
            + (days - d2)
            / (d2 - d1)
            * (np.log(last_two.iloc[-1]) - np.log(last_two.iloc[0]))
        )
    )


def synthetic_snapshot(engine):
    snapshot = object.__new__(MarketSnapshot)
    snapshot.ticker = "TEST"
    snapshot.spot = engine.spot
    snapshot.vol_engine = engine
    snapshot._iv_cache = {}
    snapshot.rates_df = {"1M": 0.03, "2Y": 0.03}
    snapshot._rate_override = snapshot.rates_df
    snapshot.data_sources = {
        "spot": "override",
        "rates": "override",
        "dividend_yield": "override",
    }
    snapshot.dividend_yield = 0.0
    snapshot.resolved_market_inputs = {}
    snapshot.get_rate = lambda days: 0.03
    snapshot.get_rate_with_source = lambda days: (0.03, "manual_override")
    snapshot.get_dividend_yield = lambda days: 0.0
    snapshot.get_dividend_yield_with_source = lambda days: (
        0.0,
        "manual_override",
    )
    return snapshot


def test_existing_in_range_svi_interpolation_is_unchanged():
    engine = synthetic_svi_engine()
    days = 331
    strike = 100.0 * np.exp(0.03 * days / 365)

    params = engine.svi_params.sort_values("days")
    variances = params["a"].to_numpy()
    expected = np.sqrt(np.interp(days, params["days"], variances) * 365 / days)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        actual = engine.get_svi_iv(days, strike)

    assert actual == pytest.approx(expected, rel=1e-14)


def test_extrapolates_three_days_beyond_last_maturity():
    engine = synthetic_svi_engine()
    forward = target_forward(engine, 365)
    strike = forward * np.exp(0.1)

    with pytest.warns(RuntimeWarning, match="extrapolat"):
        iv = engine.get_svi_iv(365, strike)

    forward_variance = (0.05 - 0.04) / (362 - 300)
    expected_variance = 0.05 + (365 - 362) * forward_variance
    assert iv == pytest.approx(np.sqrt(expected_variance * 365 / 365))


def test_snapshot_rejects_extrapolation_beyond_configured_limit():
    market = synthetic_snapshot(synthetic_svi_engine())

    with pytest.raises(ValueError, match="volatility"):
        market.get_iv(100.0, 400, model="svi", max_extrapolation_days=30)


def test_extrapolation_rejects_unsupported_strike_range():
    engine = synthetic_svi_engine()
    strike = target_forward(engine, 365) * np.exp(0.6)

    assert engine.get_svi_iv(365, strike) is None


def test_negative_forward_variance_is_rejected():
    engine = synthetic_svi_engine(last_variance=0.03)
    strike = target_forward(engine, 365)

    with pytest.raises(ValueError, match="forward variance"):
        engine.get_svi_iv(365, strike)


def test_extrapolation_is_continuous_at_last_calibrated_maturity():
    engine = synthetic_svi_engine()
    endpoint_strike = target_forward(engine, 362)
    endpoint_iv = engine.get_svi_iv(362, endpoint_strike)
    nearby_strike = target_forward(engine, 362.000001)

    with pytest.warns(RuntimeWarning, match="extrapolat"):
        nearby_iv = engine.get_svi_iv(362.000001, nearby_strike)

    assert nearby_iv == pytest.approx(endpoint_iv, abs=1e-8)


def test_extrapolated_smile_has_no_butterfly_arbitrage():
    engine = synthetic_svi_engine()
    days = 365
    forward = target_forward(engine, days)
    strikes = forward * np.exp(np.linspace(-0.2, 0.2, 9))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        ivs = np.array([engine.get_svi_iv(days, strike) for strike in strikes])

    time = days / 365
    rate = np.log(forward / engine.spot) / time
    discount = np.exp(-rate * time)
    d1 = (np.log(forward / strikes) + 0.5 * ivs**2 * time) / (
        ivs * np.sqrt(time)
    )
    d2 = d1 - ivs * np.sqrt(time)
    calls = discount * (forward * norm.cdf(d1) - strikes * norm.cdf(d2))

    assert np.all(np.diff(calls, n=2) >= -1e-10)


def test_autocallable_pricing_and_greeks_use_extrapolated_svi():
    market = synthetic_snapshot(synthetic_svi_engine())
    note = Autocallable(
        initial_spots=(100.0,),
        observation_days=(365,),
        coupon=0.01,
        coupon_barrier=0.8,
        call_barrier=1.0,
        knock_in=0.6,
    )

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        price = note.price_from_market([market], paths=5000, seed=7)
        greeks = note.greeks_from_market([market], paths=2000, seed=7, bump=0.01)

    assert price.price > 0
    assert np.isfinite(price.standard_error)
    assert all(np.isfinite(greeks[name]) for name in ("rho",))
    assert all(np.isfinite(value) for name in ("delta", "gamma", "vega") for value in greeks[name])
