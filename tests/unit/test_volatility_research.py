import numpy as np
import pytest
from scipy.stats import norm

from derivpricing.analytics.volatility_research import (
    SVIParameters,
    butterfly,
    forward_delta,
    forward_delta_to_strike,
    forward_variance_matrix,
    forward_volatility_matrix,
    linear_smile_delta_to_strike,
    realized_volatility,
    realized_volatility_from_prices,
    risk_neutral_density_from_svi,
    risk_reversal,
    rolling_realized_volatility,
    rolling_volatility_cone,
    smile_curvature,
    smile_skew,
    svi_arbitrage_checks,
    svi_call_prices,
    svi_delta_to_strike,
    svi_implied_volatility,
    svi_total_variance,
    validate_svi_surface_calendar,
)


def test_realized_volatility_is_vectorized_and_rejects_nonfinite_inputs():
    returns = np.array([[0.01, -0.01, 0.02], [0.03, -0.03, 0.00]])
    expected = np.sqrt(252 * np.sum(returns**2, axis=1) / 3)

    np.testing.assert_allclose(realized_volatility(returns), expected)
    assert realized_volatility(np.array([0.01, -0.01]), annualization=4) == pytest.approx(
        0.02
    )
    with pytest.raises(ValueError, match="finite"):
        realized_volatility([0.01, np.nan])


def test_realized_volatility_from_prices_matches_log_returns():
    prices = np.array([100.0, 101.0, 99.5, 102.0])

    log_returns = np.diff(np.log(prices))
    expected = np.sqrt(252 * np.mean(log_returns**2))
    assert realized_volatility_from_prices(prices) == pytest.approx(expected)


def test_rolling_volatility_and_cone_are_deterministic():
    returns = np.array([1.0, 2.0, -1.0, -2.0], dtype=float)

    rolling = rolling_realized_volatility(returns, 2, annualization=1)
    np.testing.assert_allclose(rolling, np.sqrt([2.5, 2.5, 2.5]))

    cone = rolling_volatility_cone(
        returns,
        windows=(2, 4),
        annualization=1,
        quantiles=(0.0, 0.5, 1.0),
    )
    np.testing.assert_allclose(
        cone,
        [
            [np.sqrt(2.5), np.sqrt(2.5), np.sqrt(2.5)],
            [np.sqrt(2.5), np.sqrt(2.5), np.sqrt(2.5)],
        ],
    )


def test_forward_variance_and_volatility_matrices():
    expiries = np.array([1.0, 2.0, 3.0])
    total_variance = np.array([0.04, 0.12, 0.24])
    vols = np.sqrt(total_variance / expiries)

    variance = forward_variance_matrix(expiries, vols)
    np.testing.assert_allclose(
        variance,
        np.array(
            [
                [np.nan, 0.08, 0.10],
                [np.nan, np.nan, 0.12],
                [np.nan, np.nan, np.nan],
            ]
        ),
        equal_nan=True,
    )
    np.testing.assert_allclose(np.sqrt(variance), forward_volatility_matrix(expiries, vols))

    with pytest.raises(ValueError, match="decreases"):
        forward_variance_matrix([1.0, 2.0], [0.30, 0.10])


def test_svi_variance_and_volatility_support_flat_and_structured_parameters():
    flat = SVIParameters(a=0.02, b=0.0, rho=0.0, m=0.0, sigma=0.5)
    np.testing.assert_allclose(svi_total_variance([-0.2, 0.0, 0.2], flat), 0.02)
    np.testing.assert_allclose(svi_implied_volatility([-0.2, 0.2], 0.5, flat), 0.2)

    values = (0.03, 0.04, -0.25, 0.01, 0.30)
    k = np.array([-0.1, 0.1])
    direct = svi_total_variance(k, *values)
    x = k - values[3]
    expected = values[0] + values[1] * (
        values[2] * x + np.sqrt(x**2 + values[4] ** 2)
    )
    np.testing.assert_allclose(direct, expected)


@pytest.mark.parametrize("option_type,delta", [("call", 0.25), ("put", -0.25)])
def test_forward_delta_inversion_round_trips(option_type, delta):
    strike = forward_delta_to_strike(
        delta, forward=100.0, expiry=0.5, volatility=0.20, option_type=option_type
    )

    assert forward_delta(strike, 100.0, 0.5, 0.20, option_type) == pytest.approx(delta)


def test_svi_and_linear_smiles_invert_forward_delta_without_extrapolation():
    flat = SVIParameters(a=0.02, b=0.0, rho=0.0, m=0.0, sigma=0.4)
    target = np.array([0.25, 0.50, 0.75])
    expected = 100.0 * np.exp(
        -norm.ppf(target) * 0.20 * np.sqrt(0.5) + 0.5 * (0.20 * np.sqrt(0.5)) ** 2
    )

    svi_strikes = svi_delta_to_strike(target, 100.0, 0.5, flat)
    linear_strikes = linear_smile_delta_to_strike(
        target,
        100.0,
        0.5,
        np.array([-0.5, 0.0, 0.5]),
        np.array([0.20, 0.20, 0.20]),
    )
    np.testing.assert_allclose(svi_strikes, expected, rtol=2e-10)
    np.testing.assert_allclose(linear_strikes, expected, rtol=2e-10)

    with pytest.raises(ValueError, match="outside"):
        linear_smile_delta_to_strike(
            0.9999, 100.0, 0.5, [-0.1, 0.1], [0.20, 0.20]
        )


def test_rr_butterfly_skew_and_curvature():
    put, atm, call = 0.27, 0.20, 0.23

    assert risk_reversal(put, call) == pytest.approx(-0.04)
    assert butterfly(put, atm, call) == pytest.approx(0.05)
    assert smile_skew(put, call, left_moneyness=-0.1, right_moneyness=0.1) == pytest.approx(
        -0.2
    )
    assert smile_curvature(put, atm, call, width=0.1) == pytest.approx(10.0)


def test_svi_call_prices_and_risk_neutral_density_recover_black_density():
    forward, expiry, volatility = 100.0, 0.5, 0.20
    params = SVIParameters(a=volatility**2 * expiry, b=0.0, rho=0.0, m=0.0, sigma=0.5)
    strikes = np.linspace(85.0, 115.0, 121)

    calls = svi_call_prices(strikes, forward, expiry, params)
    density = risk_neutral_density_from_svi(strikes, forward, expiry, params)
    d2 = (
        np.log(forward / strikes)
        - 0.5 * volatility**2 * expiry
    ) / (volatility * np.sqrt(expiry))
    expected = norm.pdf(d2) / (strikes * volatility * np.sqrt(expiry))

    assert np.all(np.diff(calls) < 0)
    np.testing.assert_allclose(density[10:-10], expected[10:-10], rtol=5e-3, atol=5e-6)


def test_arbitrage_and_finite_validation():
    flat = SVIParameters(a=0.04, b=0.0, rho=0.0, m=0.0, sigma=0.5)
    grid = np.linspace(-1.0, 1.0, 41)

    checks = svi_arbitrage_checks(grid, flat)
    assert checks["valid"]
    assert checks["butterfly"]

    with pytest.raises(ValueError, match="nonpositive"):
        SVIParameters(a=-0.1, b=0.0, rho=0.0, m=0.0, sigma=0.5)
    with pytest.raises(ValueError, match="strictly between"):
        SVIParameters(a=0.1, b=0.1, rho=1.0, m=0.0, sigma=0.5)

    with pytest.raises(ValueError, match="volatility"):
        forward_delta_to_strike(0.25, 100.0, 1.0, np.inf)


def test_svi_surface_calendar_validation_reports_decreases():
    grid = np.linspace(-0.5, 0.5, 11)
    first = SVIParameters(a=0.04, b=0.0, rho=0.0, m=0.0, sigma=0.5)
    second = SVIParameters(a=0.06, b=0.0, rho=0.0, m=0.0, sigma=0.5)

    valid = validate_svi_surface_calendar([0.25, 0.5], [first, second], grid)
    assert valid["valid"]

    invalid = validate_svi_surface_calendar([0.25, 0.5], [second, first], grid)
    assert not invalid["valid"]
    assert not invalid["calendar"]
