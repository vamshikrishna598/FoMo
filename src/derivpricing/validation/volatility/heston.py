"""QuantLib and Monte Carlo controls for the Heston characteristic function."""

from __future__ import annotations

from math import exp

import numpy as np

from ..schema import BenchmarkStrength, TestCategory, ValidationResult, timed_validation


def validate_heston_feller(
    parameters: dict[str, float],
    *,
    enforced: bool | None = None,
) -> ValidationResult:
    """Report the Feller margin independently of whether calibration enforced it."""
    values = np.asarray(
        [parameters[name] for name in ("v0", "kappa", "theta", "xi", "rho")],
        dtype=float,
    )
    if not np.isfinite(values).all():
        raise ValueError("Heston parameters must be finite")
    margin = 2.0 * parameters["kappa"] * parameters["theta"] - parameters["xi"] ** 2
    status = "PASS" if margin >= 0.0 else "REVIEW"
    return ValidationResult.from_values(
        instrument="stochastic_volatility",
        model="heston",
        pricing_engine="Heston parameter set",
        test_category=TestCategory.CALIBRATION,
        benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
        reference_methodology="Feller boundary condition 2*kappa*theta-xi^2 >= 0",
        production_result=margin,
        reference_result=0.0,
        absolute_tolerance=0.0,
        status=status,
        input_parameters={**parameters, "enforced": enforced},
        explanation=(
            "The parameter set satisfies the Feller condition."
            if margin >= 0.0
            else "The parameter set reaches the zero-variance boundary; enforcement is recommended."
        ),
    )


def validate_heston_quantlib(
    spot: float,
    strike: float,
    days: float,
    rate: float,
    parameters: dict[str, float],
    *,
    dividend_yield: float = 0.0,
    absolute_tolerance: float = 2e-5,
) -> ValidationResult:
    """Cross-check the production characteristic function with QuantLib."""
    from derivpricing.analytics.implied_vol import HestonModel

    try:
        import QuantLib as ql
    except ModuleNotFoundError:
        return ValidationResult.from_values(
            instrument="european_call",
            model="heston",
            pricing_engine="HestonModel.call",
            test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
            reference_methodology="QuantLib AnalyticHestonEngine",
            production_result=None,
            reference_result=None,
            absolute_tolerance=absolute_tolerance,
            status="UNAVAILABLE",
            explanation="QuantLib is not installed.",
        )
    with timed_validation() as timer:
        time = days / 365.0
        production = HestonModel(**parameters).call(
            spot, strike, days, rate, dividend_yield
        )
        today = ql.Date(2, 1, 2025)
        if days <= 0 or not float(days).is_integer():
            raise ValueError("QuantLib date benchmark requires positive whole days")
        previous = ql.Settings.instance().evaluationDate
        try:
            ql.Settings.instance().evaluationDate = today
            dc = ql.Actual365Fixed()
            maturity = today + ql.Period(int(days), ql.Days)
            qflat = ql.FlatForward(today, dividend_yield, dc)
            rflat = ql.FlatForward(today, rate, dc)
            underlying = ql.SimpleQuote(spot)
            process = ql.HestonProcess(
                ql.YieldTermStructureHandle(rflat),
                ql.YieldTermStructureHandle(qflat),
                ql.QuoteHandle(underlying),
                parameters["v0"],
                parameters["kappa"],
                parameters["theta"],
                parameters["xi"],
                parameters["rho"],
            )
            model = ql.HestonModel(process)
            option = ql.VanillaOption(
                ql.PlainVanillaPayoff(ql.Option.Call, strike),
                ql.EuropeanExercise(maturity),
            )
            option.setPricingEngine(ql.AnalyticHestonEngine(model))
            reference = float(option.NPV())
            if parameters.get("event_variance") and days >= parameters["event_day"]:
                # Independently integrate conditional vanilla prices over the event.
                jump = parameters["event_variance"]
                nodes, weights = np.polynomial.hermite.hermgauss(48)
                reference = 0.
                for z, weight in zip(nodes, weights):
                    underlying.setValue(spot * exp(np.sqrt(2*jump)*z - jump/2))
                    reference += float(weight*option.NPV()/np.sqrt(np.pi))
        finally:
            ql.Settings.instance().evaluationDate = previous
    return ValidationResult.from_values(
        instrument="european_call",
        model="heston",
        pricing_engine="HestonModel.call",
        test_category=TestCategory.PRICE,
        benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
        reference_methodology="QuantLib HestonProcess + AnalyticHestonEngine",
        production_result=production,
        reference_result=reference,
        absolute_tolerance=absolute_tolerance,
        input_parameters={**parameters, "spot": spot, "strike": strike, "days": days},
        numerical_resolution={"integration_limit": 1e-11, "quantlib_time": time},
        runtime_ms=timer.elapsed_ms,
        explanation="Production characteristic-function price agrees with QuantLib.",
    )


def validate_heston_mc_cf(
    spot: float,
    strike: float,
    days: float,
    rate: float,
    parameters: dict[str, float],
    *,
    dividend_yield: float = 0.0,
    paths: int = 50_000,
    steps: int = 64,
    seed: int = 2026,
    standard_errors: float = 4.0,
) -> ValidationResult:
    """Cross-check characteristic-function pricing with an antithetic Heston MC."""
    from derivpricing.analytics.implied_vol import HestonModel

    if paths < 2 or steps < 1:
        raise ValueError("paths must be at least 2 and steps at least 1")
    rng = np.random.default_rng(seed)
    half = paths // 2
    time = days / 365.0
    dt = time / steps
    rho = parameters["rho"]
    root_rho = np.sqrt(max(0.0, 1.0 - rho**2))
    with timed_validation() as timer:
        production = HestonModel(**parameters).call(
            spot, strike, days, rate, dividend_yield
        )
        spot_plus = np.full(half, spot, dtype=float)
        spot_minus = np.full(half, spot, dtype=float)
        variance_plus = np.full(half, parameters["v0"], dtype=float)
        variance_minus = np.full(half, parameters["v0"], dtype=float)
        for _ in range(steps):
            z = rng.standard_normal((2, half))
            zv = z[0]
            zs = z[1]
            stock_shock = rho * zv + root_rho * zs
            for stock, variance, shock, variance_shock in (
                (spot_plus, variance_plus, stock_shock, zv),
                (spot_minus, variance_minus, -stock_shock, -zv),
            ):
                positive = np.maximum(variance, 0.0)
                drift = (rate - dividend_yield - 0.5 * positive) * dt
                stock[:] *= np.exp(drift + np.sqrt(positive * dt) * shock)
                variance[:] = np.maximum(
                    positive
                    + parameters["kappa"] * (parameters["theta"] - positive) * dt
                    + parameters["xi"] * np.sqrt(positive * dt) * variance_shock,
                    0.0,
                )
        if parameters.get("event_variance") and days >= parameters["event_day"]:
            jump = parameters["event_variance"]
            z = np.sqrt(jump)*rng.standard_normal(half)
            spot_plus *= np.exp(z - jump/2)
            spot_minus *= np.exp(-z - jump/2)
        pairs = 0.5 * (
            np.maximum(spot_plus - strike, 0.0)
            + np.maximum(spot_minus - strike, 0.0)
        )
        discount = exp(-rate * time)
        samples = discount * pairs
        reference = float(np.mean(samples))
        standard_error = float(np.std(samples, ddof=1) / np.sqrt(half))
    limit = standard_errors * standard_error
    interval = (reference - limit, reference + limit)
    return ValidationResult.from_values(
        instrument="european_call",
        model="heston",
        pricing_engine="HestonModel.call",
        test_category=TestCategory.STATISTICAL,
        benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
        reference_methodology="antithetic full-truncation Euler Monte Carlo",
        production_result=production,
        reference_result=reference,
        absolute_tolerance=limit,
        standard_error=standard_error,
        confidence_interval=interval,
        random_seed=seed,
        input_parameters={**parameters, "spot": spot, "strike": strike, "days": days},
        numerical_resolution={"paths": paths, "steps": steps, "antithetic_pairs": half},
        runtime_ms=timer.elapsed_ms,
        explanation=(
            "Characteristic-function and Monte Carlo prices agree within "
            f"{standard_errors:g} SE."
        ),
    )
