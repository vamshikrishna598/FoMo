import numpy as np
import pandas as pd
import pytest

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.validation.schema import ValidationResult
from derivpricing.validation.volatility import (
    adaptive_butterfly_minimum,
    brent_implied_volatility,
    calibration_metrics,
    independent_bsm_price,
    run_validations,
    validate_dupire_flat_vol,
    validate_dupire_tolerance,
    validate_heston_feller,
    validate_heston_mc_cf,
    validate_heston_quantlib,
    validate_holdout_calibration,
    validate_implied_volatility,
    validate_linear_surface,
    validate_svi_butterfly,
    validate_svi_calendar,
)


def flat_engine():
    engine = volEngine.__new__(volEngine)
    days = (30.0, 90.0, 180.0)
    rows = []
    for day in days:
        forward = 100.0
        for k in (-0.2, -0.1, 0.0, 0.1, 0.2):
            rows.append(
                {
                    "days": day,
                    "strike": forward * np.exp(k),
                    "forward": forward,
                    "log_moneyness": k,
                    "iv_mid": 0.20,
                    "total_variance": 0.04 * day / 365.0,
                }
            )
    engine.vols_df = pd.DataFrame(rows)
    engine.svi_params = pd.DataFrame(
        {
            "days": days,
            "a": [0.04 * day / 365.0 for day in days],
            "b": [0.0] * 3,
            "rho": [0.0] * 3,
            "m": [0.0] * 3,
            "sigma": [0.1] * 3,
        }
    )
    return engine


@pytest.mark.parametrize("option_type", ["call", "put"])
def test_independent_brent_iv_reprices_and_matches_production(option_type):
    spot, strike, expiry, rate, dividend, volatility = 100.0, 107.0, 0.7, 0.03, 0.01, 0.31
    price = independent_bsm_price(
        spot, strike, expiry, volatility, rate, dividend, option_type
    )
    reference = brent_implied_volatility(
        spot, strike, expiry, price, rate, dividend, option_type
    )
    result = validate_implied_volatility(
        spot,
        strike,
        expiry,
        price,
        rate=rate,
        dividend_yield=dividend,
        option_type=option_type,
    )

    assert reference == pytest.approx(volatility, abs=2e-10)
    assert result.status == "PASS"
    assert result.numerical_resolution["price_residual"] < 1e-8
    residual = abs(
        independent_bsm_price(
            spot,
            strike,
            expiry,
            result.production_result,
            rate,
            dividend,
            option_type,
        )
        - price
    )
    assert residual < 1e-8


def test_production_iv_checks_price_residual_before_newton_convergence():
    values = (
        459209882.44174004,
        415745748.70404994,
        7.434176805047894,
        0.03375952623227846,
        0.016972212747751805,
        0.07010481924134561,
    )
    spot, strike, expiry, volatility, rate, dividend = values
    price = independent_bsm_price(
        spot, strike, expiry, volatility, rate, dividend, "put"
    )

    production = volEngine.implied_volatility(
        spot, strike, expiry, "put", price, rate, dividend
    )
    residual = abs(
        independent_bsm_price(
            spot, strike, expiry, production, rate, dividend, "put"
        )
        - price
    )

    assert residual <= max(1e-10, abs(price) * 1e-14)


def test_linear_surface_uses_independent_total_variance_benchmark():
    result = validate_linear_surface(flat_engine(), 60.0, 102.0)

    assert result.status == "PASS"
    assert result.production_result == pytest.approx(0.20, abs=1e-12)
    assert result.reference_result == pytest.approx(0.20, abs=1e-12)


def test_svi_diagnostics_are_adaptive_and_cover_calendar_order():
    flat = {"a": 0.04, "b": 0.0, "rho": 0.0, "m": 0.0, "sigma": 0.2}
    invalid = {"a": 0.0001, "b": 0.8, "rho": -0.7, "m": 0.03, "sigma": 0.002}

    diagnostic = adaptive_butterfly_minimum(invalid, -0.25, 0.25)
    butterfly = validate_svi_butterfly(invalid, -0.25, 0.25)
    calendar_ok = validate_svi_calendar(flat, {**flat, "a": 0.06}, -1.0, 1.0)
    calendar_bad = validate_svi_calendar({**flat, "a": 0.06}, flat, -1.0, 1.0)

    assert diagnostic["minimum_g"] < 0.0
    assert diagnostic["grid_points"] > 17
    assert butterfly.status == "FAIL"
    assert calendar_ok.status == "PASS"
    assert calendar_bad.status == "FAIL"


def test_dupire_flat_identity_and_tolerance_change_status():
    engine = flat_engine()
    identity = validate_dupire_flat_vol(engine, 100.0, 60.0)
    strict = validate_dupire_tolerance(engine, 100.0, 60.0, tolerance_bp=0.0)
    relaxed = validate_dupire_tolerance(engine, 100.0, 60.0, tolerance_bp=100.0)

    assert identity.status == "PASS"
    assert identity.production_result == pytest.approx(0.20)
    assert strict.status == "REVIEW"
    assert relaxed.status == "PASS"


def test_heston_quantlib_and_antithetic_mc_agree():
    ql = pytest.importorskip("QuantLib")
    assert ql is not None
    params = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.30,
        "rho": -0.50,
    }
    quantlib = validate_heston_quantlib(
        100.0, 105.0, 90.0, 0.03, params, dividend_yield=0.01
    )
    monte_carlo = validate_heston_mc_cf(
        100.0,
        105.0,
        90.0,
        0.03,
        params,
        dividend_yield=0.01,
        paths=20_000,
        steps=48,
        seed=7,
    )

    assert quantlib.status == "PASS"
    assert monte_carlo.status == "PASS"
    assert monte_carlo.confidence_interval is not None
    assert monte_carlo.standard_error > 0.0


def test_heston_feller_diagnostic_reports_unenforced_boundary():
    valid = {
        "v0": 0.04, "kappa": 2.0, "theta": 0.04, "xi": 0.30, "rho": -0.5
    }
    invalid = {**valid, "xi": 0.6}

    assert validate_heston_feller(valid, enforced=False).status == "PASS"
    assert validate_heston_feller(invalid, enforced=False).status == "REVIEW"


def test_calibration_metrics_report_fit_holdout_and_spread_controls():
    metrics = calibration_metrics(
        [0.20, 0.21, 0.22],
        [0.202, 0.207, 0.225],
        bids=[1.0, 1.0, 1.0],
        asks=[0.1, 0.1, 0.1],
    )

    assert metrics["count"] == 3
    assert metrics["iv_bias_pts"] == pytest.approx((0.2 - 0.3 + 0.5) / 3)
    assert metrics["iv_rmse_pts"] == pytest.approx(np.sqrt((0.2**2 + 0.3**2 + 0.5**2) / 3))
    assert metrics["inside_pct"] is None


def test_holdout_calibration_is_scored_separately():
    result = validate_holdout_calibration(
        [0.20, 0.22],
        [0.201, 0.219],
        [0.24, 0.26],
        [0.23, 0.28],
        fit_tolerance_pts=0.2,
        holdout_tolerance_pts=1.6,
    )

    assert result.status == "PASS"
    assert result.numerical_resolution["fit"]["count"] == 2
    assert result.numerical_resolution["holdout"]["count"] == 2
    assert result.production_result == pytest.approx(
        np.sqrt((1.0**2 + 2.0**2) / 2)
    )


def test_registered_suite_returns_results_only_and_is_repeatable():
    first = run_validations()
    second = run_validations()

    assert first and all(isinstance(item, ValidationResult) for item in first)
    assert [item.status for item in first] == [item.status for item in second]
