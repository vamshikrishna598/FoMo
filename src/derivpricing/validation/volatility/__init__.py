"""Independent validation controls for volatility models and surfaces."""

from math import exp

import pandas as pd

from ..schema import ValidationResult
from .calibration import calibration_metrics, validate_holdout_calibration
from .dupire import validate_dupire_flat_vol, validate_dupire_tolerance
from .heston import (
    validate_heston_feller,
    validate_heston_mc_cf,
    validate_heston_quantlib,
)
from .implied_volatility import (
    brent_implied_volatility,
    independent_bsm_price,
    validate_implied_volatility,
)
from .linear_surface import independent_linear_total_variance, validate_linear_surface
from .local_vol_pde import (
    LocalVolPDEResult,
    benchmark_european_option,
    european_local_vol_pde,
    validate_boundary_stability,
)
from .svi import (
    adaptive_butterfly_minimum,
    adaptive_calendar_minimum,
    validate_svi_butterfly,
    validate_svi_calendar,
)


def _default_engine():
    from derivpricing.analytics.implied_vol import volEngine

    engine = volEngine.__new__(volEngine)
    spot, rate, dividend = 100.0, 0.03, 0.01
    expiries = (30.0, 90.0, 180.0)
    rows = []
    for day in expiries:
        forward = spot * exp((rate - dividend) * day / 365.0)
        for moneyness in (-0.2, 0.0, 0.2):
            strike = forward * exp(moneyness)
            rows.append(
                {
                    "days": day,
                    "strike": strike,
                    "forward": forward,
                    "log_moneyness": moneyness,
                    "iv_mid": 0.20,
                    "total_variance": 0.20**2 * day / 365.0,
                }
            )
    engine.spot = spot
    engine.vols_df = pd.DataFrame(rows)
    engine.svi_params = pd.DataFrame(
        {
            "days": expiries,
            "a": [0.20**2 * day / 365.0 for day in expiries],
            "b": [0.0] * 3,
            "rho": [0.0] * 3,
            "m": [0.0] * 3,
            "sigma": [0.1] * 3,
        }
    )
    return engine


def run_validations() -> list[ValidationResult]:
    """Run the deterministic fast volatility suite.

    This is the fixture level used by automatic catalog discovery. It covers
    IV, linear interpolation, SVI checks, Dupire's flat-vol identity and
    Heston QuantLib/Monte Carlo consistency. Individual validators remain
    parameterizable for extended grids, larger MC runs and calibrated data.
    """
    from .implied_volatility import independent_bsm_price

    engine = _default_engine()
    spot, strike, days = 100.0, 105.0, 90.0
    rate, dividend, volatility = 0.03, 0.01, 0.24
    price = independent_bsm_price(
        spot, strike, days / 365.0, volatility, rate, dividend, "call"
    )
    params = {"v0": 0.04, "kappa": 2.0, "theta": 0.04, "xi": 0.30, "rho": -0.50}
    svi_params = {"a": 0.02, "b": 0.0, "rho": 0.0, "m": 0.0, "sigma": 0.1}
    later = {**svi_params, "a": 0.04}
    return [
        validate_implied_volatility(
            spot, strike, days / 365.0, price,
            rate=rate, dividend_yield=dividend,
        ),
        validate_linear_surface(engine, 60.0, engine.vols_df.forward.iloc[0]),
        validate_svi_butterfly(svi_params, -0.75, 0.75),
        validate_svi_calendar(svi_params, later, -0.75, 0.75),
        validate_dupire_flat_vol(engine, 100.0, 60.0),
        validate_heston_feller(params, enforced=False),
        validate_heston_quantlib(spot, strike, days, rate, params, dividend_yield=dividend),
        validate_heston_mc_cf(
            spot, strike, days, rate, params, dividend_yield=dividend,
            paths=20_000, steps=48,
        ),
    ]


__all__ = [
    "adaptive_butterfly_minimum",
    "adaptive_calendar_minimum",
    "benchmark_european_option",
    "brent_implied_volatility",
    "calibration_metrics",
    "independent_bsm_price",
    "independent_linear_total_variance",
    "LocalVolPDEResult",
    "european_local_vol_pde",
    "run_validations",
    "validate_dupire_flat_vol",
    "validate_dupire_tolerance",
    "validate_heston_mc_cf",
    "validate_heston_feller",
    "validate_heston_quantlib",
    "validate_holdout_calibration",
    "validate_implied_volatility",
    "validate_linear_surface",
    "validate_boundary_stability",
    "validate_svi_butterfly",
    "validate_svi_calendar",
]
