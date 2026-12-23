"""Independent validation for Phase 2 path, basket and variance products."""

from __future__ import annotations

from math import exp, log, sqrt

import numpy as np
from scipy.special import ndtr

from derivpricing.instruments.equity.asian import AsianOption
from derivpricing.instruments.equity.barrier import BarrierOption
from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.lookback import LookbackOption
from derivpricing.instruments.equity.variance_swap import VarianceSwap

from .schema import BenchmarkStrength, TestCategory, ValidationResult


def _result(**kwargs) -> ValidationResult:
    return ValidationResult.from_values(**kwargs)


def _option(
    spot: float,
    strike: float,
    rate: float,
    volatility: float,
    dividend: float,
    time: float,
    option_type: str,
) -> float:
    """Black-Scholes-Merton benchmark written independently of production."""
    if time == 0 or volatility == 0:
        sign = 1.0 if option_type == "call" else -1.0
        return exp(-rate * time) * max(
            sign * (spot * exp((rate - dividend) * time) - strike), 0.0
        )
    width = volatility * sqrt(time)
    d1 = (
        log(spot / strike)
        + (rate - dividend + 0.5 * volatility * volatility) * time
    ) / width
    d2 = d1 - width
    sign = 1.0 if option_type == "call" else -1.0
    return float(
        sign
        * (
            spot * exp(-dividend * time) * ndtr(sign * d1)
            - strike * exp(-rate * time) * ndtr(sign * d2)
        )
    )


def _normal_paths(
    fixing_times: np.ndarray,
    spot: float,
    rate: float,
    volatility: float,
    dividend: float,
    paths: int,
    seed: int,
) -> np.ndarray:
    increments = np.diff(np.concatenate(([0.0], fixing_times)))
    rng = np.random.default_rng(seed)
    normals = rng.standard_normal((paths, len(fixing_times)))
    log_steps = (
        (rate - dividend - 0.5 * volatility * volatility) * increments
        + volatility * np.sqrt(increments) * normals
    )
    return spot * np.exp(np.cumsum(log_steps, axis=1))


def validate_asian(seed: int = 1901, paths: int = 40_000) -> list[ValidationResult]:
    """Validate geometric averaging and independent arithmetic control MC."""
    spot, strike, rate, vol, dividend, days = 100.0, 100.0, 0.03, 0.25, 0.01, 120
    fixing_days = (20, 40, 60, 80, 100, 120)
    past = (97.0, 99.0)
    inputs = {
        "spot": spot, "strike": strike, "days": days, "rate": rate,
        "volatility": vol, "dividend_yield": dividend,
        "fixing_days": fixing_days, "past_fixings": past,
    }
    geometric = AsianOption(
        strike, days, "call", "geometric", fixing_days, past
    )
    arithmetic = AsianOption(
        strike, days, "call", "arithmetic", fixing_days, past
    )
    times = np.asarray(fixing_days, dtype=float) / 365.0
    count = len(times) + len(past)
    mean = (
        sum(log(value) for value in past)
        + len(times) * log(spot)
        + (rate - dividend - 0.5 * vol * vol) * times.sum()
    ) / count
    increments = np.diff(np.concatenate(([0.0], times)))
    weights = np.arange(len(times), 0, -1, dtype=float) / count
    variance = vol * vol * np.dot(increments, weights * weights)
    width = sqrt(variance)
    if width:
        d2 = (mean - log(strike)) / width
        reference = exp(-rate * days / 365.0) * (
            exp(mean + variance / 2.0) * ndtr(d2 + width)
            - strike * ndtr(d2)
        )
    else:
        reference = exp(-rate * days / 365.0) * max(exp(mean) - strike, 0.0)
    production_geo = geometric.price_geometric(spot, rate, vol, dividend)

    sampled = _normal_paths(times, spot, rate, vol, dividend, paths, seed)
    geometric_levels = np.exp(
        (np.log(sampled).sum(axis=1) + sum(log(value) for value in past)) / count
    )
    arithmetic_levels = (sampled.sum(axis=1) + sum(past)) / count
    discount = exp(-rate * days / 365.0)
    geo_payoff = discount * np.maximum(geometric_levels - strike, 0.0)
    arithmetic_payoff = discount * np.maximum(arithmetic_levels - strike, 0.0)
    controlled = arithmetic_payoff - geo_payoff + reference
    standard_error = float(np.std(controlled, ddof=1) / sqrt(paths))
    uncontrolled_se = float(np.std(arithmetic_payoff, ddof=1) / sqrt(paths))
    production_mc = arithmetic.price_mc(
        spot, rate, vol, paths=paths, seed=seed, q=dividend, control=True
    )
    return [
        _result(
            instrument="Asian", model="flat GBM", pricing_engine="geometric analytic",
            test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="closed-form lognormal moments on fixing schedule",
            production_result=production_geo, reference_result=reference,
            absolute_tolerance=2e-10, input_parameters=inputs,
        ),
        _result(
            instrument="Asian", model="flat GBM", pricing_engine="controlled Monte Carlo",
            test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="independent exact-step GBM geometric control",
            production_result=production_mc.price, reference_result=float(controlled.mean()),
            absolute_tolerance=5.0 * (standard_error + production_mc.standard_error),
            standard_error=production_mc.standard_error,
            confidence_interval=production_mc.ci95, random_seed=seed,
            numerical_resolution={"paths": paths, "fixings": len(fixing_days)},
            input_parameters=inputs,
        ),
        _result(
            instrument="Asian", model="flat GBM", pricing_engine="controlled Monte Carlo",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="paired arithmetic and geometric payoff standard errors",
            production_result=production_mc.standard_error,
            reference_result=uncontrolled_se, absolute_tolerance=0.0,
            status="PASS" if production_mc.standard_error < uncontrolled_se else "REVIEW",
            explanation="Geometric control should lower arithmetic-Asian sampling variance.",
            random_seed=seed, numerical_resolution={"paths": paths},
            input_parameters=inputs,
        ),
    ]


def validate_barrier() -> list[ValidationResult]:
    """Exercise every call/put, up/down, in/out parity pair."""
    spot, strike, rate, vol, dividend, days = 100.0, 105.0, 0.03, 0.24, 0.01, 180
    rows: list[ValidationResult] = []
    for direction, barrier in (("down", 85.0), ("up", 115.0)):
        for option_type in ("call", "put"):
            in_option = BarrierOption(
                strike, days, option_type, barrier, f"{direction}_in"
            )
            out_option = BarrierOption(
                strike, days, option_type, barrier, f"{direction}_out"
            )
            pair = (
                in_option.price_analytic(spot, rate, vol, dividend)
                + out_option.price_analytic(spot, rate, vol, dividend)
            )
            vanilla = _option(
                spot, strike, rate, vol, dividend, days / 365.0, option_type
            )
            rows.append(
                _result(
                    instrument="Barrier", model="flat GBM",
                    pricing_engine="continuous analytic",
                    test_category=TestCategory.PARITY,
                    benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                    reference_methodology="independent vanilla BSM and in + out = vanilla",
                    production_result=pair, reference_result=vanilla,
                    absolute_tolerance=1e-9,
                    input_parameters={
                        "spot": spot, "strike": strike, "barrier": barrier,
                        "days": days, "option_type": option_type,
                        "direction": direction, "rate": rate, "volatility": vol,
                        "dividend_yield": dividend,
                    },
                )
            )
    return rows


def _lookback_bridge_mc(
    option: LookbackOption,
    spot: float,
    rate: float,
    vol: float,
    dividend: float,
    paths: int,
    seed: int,
) -> tuple[float, float]:
    times = np.linspace(1.0 / 365.0, option.days / 365.0, 60)
    steps = len(times)
    increments = np.diff(np.concatenate(([0.0], times)))
    normals, exponentials = [
        np.random.default_rng(value)
        for value in np.random.SeedSequence(seed).spawn(2)
    ]
    direction = 1.0 if option.uses_high else -1.0
    x = np.zeros(paths)
    historical = option.historical_extreme
    observed = (
        spot
        if historical is None
        else (max if option.uses_high else min)(spot, historical)
    )
    best = np.full(paths, direction * log(observed / spot))
    for index in range(steps):
        dt = increments[index]
        y = x + direction * (
            (rate - dividend - 0.5 * vol * vol) * dt
            + vol * sqrt(dt) * normals.standard_normal(paths)
        )
        maximum = (
            x
            + y
            + np.sqrt((x - y) ** 2 + 2.0 * vol * vol * dt * exponentials.exponential(size=paths))
        ) / 2.0
        best = np.maximum(best, maximum)
        x = y
    terminal = spot * np.exp(direction * x)
    extreme = spot * np.exp(direction * best)
    if option.strike is None:
        payoff = (
            terminal - extreme
            if option.option_type == "call"
            else extreme - terminal
        )
    else:
        sign = 1.0 if option.option_type == "call" else -1.0
        payoff = np.maximum(sign * (extreme - option.strike), 0.0)
    discounted = exp(-rate * option.days / 365.0) * payoff
    return float(discounted.mean()), float(np.std(discounted, ddof=1) / sqrt(paths))


def validate_lookback(seed: int = 1902, paths: int = 60_000) -> list[ValidationResult]:
    """Cross-check continuous extrema and deterministic floating-payoff identities."""
    spot, rate, vol, dividend, days = 100.0, 0.03, 0.25, 0.01, 90
    rows = []
    contracts = (
        ("floating call", LookbackOption(None, days, "call")),
        ("floating put", LookbackOption(None, days, "put")),
        ("fixed call", LookbackOption(100.0, days, "call")),
        ("fixed put", LookbackOption(100.0, days, "put")),
    )
    for offset, (name, option) in enumerate(contracts):
        production = option.price_mc(
            spot, rate, vol, paths=paths, seed=seed + offset, q=dividend
        )
        benchmark, benchmark_se = _lookback_bridge_mc(
            option, spot, rate, vol, dividend, paths, seed + offset
        )
        analytic = option.price_analytic(spot, rate, vol, dividend)
        rows.append(
            _result(
                instrument="Lookback", model="flat GBM",
                pricing_engine="Brownian-bridge Monte Carlo",
                test_category=TestCategory.PRICE,
                benchmark_strength=BenchmarkStrength.STATISTICAL,
                reference_methodology=(
                    "independent bridge extrema plus analytic extreme benchmark"
                ),
                production_result=production.price,
                reference_result=benchmark,
                absolute_tolerance=6.0 * (production.standard_error + benchmark_se),
                standard_error=production.standard_error,
                confidence_interval=production.ci95,
                random_seed=seed + offset,
                numerical_resolution={"paths": paths, "steps": 30},
                metadata={"analytic_benchmark": analytic, "case": name},
            )
        )
        rows.append(
            _result(
                instrument="Lookback", model="flat GBM",
                pricing_engine="continuous analytic",
                test_category=TestCategory.PRICE,
                benchmark_strength=BenchmarkStrength.STATISTICAL,
                reference_methodology="independent Brownian-bridge reference",
                production_result=analytic, reference_result=benchmark,
                absolute_tolerance=6.0 * benchmark_se,
                standard_error=benchmark_se, random_seed=seed + offset,
                metadata={"case": name},
            )
        )

    terminal = 103.0
    path_high, path_low = 112.0, 94.0
    floating_call = LookbackOption(None, days, "call").payoff(terminal, path_low)
    floating_put = LookbackOption(None, days, "put").payoff(terminal, path_high)
    rows.append(
        _result(
            instrument="Lookback", model="lifecycle",
            pricing_engine="payoff", test_category=TestCategory.LIFECYCLE,
            benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
            reference_methodology="(S_T - low) + (high - S_T) = high - low",
            production_result=float(floating_call + floating_put),
            reference_result=path_high - path_low, absolute_tolerance=0.0,
            input_parameters={"terminal": terminal, "high": path_high, "low": path_low},
        )
    )
    return rows


def validate_basket(seed: int = 1903, paths: int = 80_000) -> list[ValidationResult]:
    """Validate log-basket moments, geometric formula and control behavior."""
    spots = np.array([96.0, 108.0, 140.0])
    weights = np.array([0.45, 0.35, 0.20])
    vols = np.array([0.18, 0.27, 0.34])
    corr = np.array([[1.0, 0.35, 0.10], [0.35, 1.0, 0.25], [0.10, 0.25, 1.0]])
    dividends = np.array([0.0, 0.015, 0.025])
    strike, days, rate = 108.0, 365, 0.025
    option = BasketOption(strike, days, "call", tuple(weights), "geometric")
    arithmetic = BasketOption(strike, days, "call", tuple(weights), "arithmetic")
    time = days / 365.0
    log_mean = weights @ (
        np.log(spots) + (rate - dividends - 0.5 * vols * vols) * time
    )
    log_variance = time * (weights * vols) @ corr @ (weights * vols)
    width = sqrt(log_variance)
    d2 = (log_mean - log(strike)) / width
    reference = exp(-rate * time) * (
        exp(log_mean + log_variance / 2.0) * ndtr(d2 + width)
        - strike * ndtr(d2)
    )
    production = option.price_geometric(spots, rate, vols, corr, dividends)
    rows = [
        _result(
            instrument="Basket", model="correlated GBM",
            pricing_engine="geometric analytic", test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="weighted lognormal mean and covariance",
            production_result=production, reference_result=reference,
            absolute_tolerance=2e-10,
            input_parameters={"spots": spots.tolist(), "weights": weights.tolist(),
                              "volatilities": vols.tolist(), "correlation": corr.tolist(),
                              "rate": rate, "dividend_yields": dividends.tolist()},
        )
    ]

    rng = np.random.default_rng(seed)
    normals = rng.standard_normal((paths, len(weights)))
    factor = np.linalg.cholesky(corr)
    correlated = normals @ factor.T
    logs = (
        np.log(spots)
        + (rate - dividends - 0.5 * vols * vols) * time
        + vols * sqrt(time) * correlated
    )
    weighted_logs = logs @ weights
    sample_mean = float(weighted_logs.mean())
    sample_variance = float(weighted_logs.var(ddof=1))
    rows.extend([
        _result(
            instrument="Basket", model="correlated GBM",
            pricing_engine="Monte Carlo moment construction",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="sample weighted-log mean versus independent covariance",
            production_result=sample_mean, reference_result=float(log_mean),
            absolute_tolerance=5.0 * sqrt(log_variance / paths),
            standard_error=float(sqrt(log_variance / paths)),
            random_seed=seed, numerical_resolution={"paths": paths},
        ),
        _result(
            instrument="Basket", model="correlated GBM",
            pricing_engine="Monte Carlo moment construction",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="sample weighted-log covariance versus w'Sigma w",
            production_result=sample_variance, reference_result=float(log_variance),
            absolute_tolerance=8.0 * log_variance * sqrt(2.0 / (paths - 1)),
            random_seed=seed, numerical_resolution={"paths": paths},
        ),
    ])
    payoff_arithmetic = exp(-rate * time) * np.maximum(
        np.exp(logs) @ weights - strike, 0.0
    )
    payoff_geometric = exp(-rate * time) * np.maximum(
        np.exp(weighted_logs) - strike, 0.0
    )
    independent_control = payoff_arithmetic - payoff_geometric + reference
    controlled = arithmetic.price_mc(
        spots, rate, vols, corr, dividends, paths=paths, seed=seed, control=True
    )
    uncontrolled_se = float(payoff_arithmetic.std(ddof=1) / sqrt(paths))
    controlled_se = float(independent_control.std(ddof=1) / sqrt(paths))
    rows.extend([
        _result(
            instrument="Basket", model="correlated GBM",
            pricing_engine="controlled Monte Carlo", test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="independent correlated-terminal arithmetic MC",
            production_result=controlled.price,
            reference_result=float(independent_control.mean()),
            absolute_tolerance=5.0 * (controlled.standard_error + controlled_se),
            standard_error=controlled.standard_error,
            random_seed=seed, numerical_resolution={"paths": paths},
        ),
        _result(
            instrument="Basket", model="correlated GBM",
            pricing_engine="controlled Monte Carlo",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="paired geometric control variance reduction",
            production_result=controlled.standard_error,
            reference_result=uncontrolled_se, absolute_tolerance=0.0,
            status="PASS" if controlled.standard_error < uncontrolled_se else "REVIEW",
            explanation="Controlled error should be below the uncontrolled estimator.",
            random_seed=seed,
        ),
    ])
    return rows


def validate_variance_swap(seed: int = 1904, paths: int = 60_000) -> list[ValidationResult]:
    """Validate variance units, lifecycle accounting and strip integration."""
    contract = VarianceSwap(0.20, 365, 252, notional=2.0, annualization=252.0)
    prices = np.array([100.0, 101.0, 99.98, 102.02, 103.03])
    log_returns = np.diff(np.log(prices))
    realized = 252.0 * float(np.mean(log_returns * log_returns))
    rows = [
        _result(
            instrument="Variance Swap", model="realized variance",
            pricing_engine="lifecycle", test_category=TestCategory.LIFECYCLE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="direct annualized squared log-return sum",
            production_result=contract.realized_variance(prices),
            reference_result=realized, absolute_tolerance=2e-16,
            input_parameters={"prices": prices.tolist()},
        ),
        _result(
            instrument="Variance Swap", model="variance points",
            pricing_engine="payoff", test_category=TestCategory.LIFECYCLE,
            benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
            reference_methodology="notional x 10000 x (variance - K^2)",
            production_result=contract.payoff(0.0625),
            reference_result=2.0 * 10_000.0 * (0.0625 - 0.20 * 0.20),
            absolute_tolerance=2e-12,
        ),
    ]
    all_prices = np.array([100.0 * exp(0.001 * index) for index in range(253)])
    settlement_reference = contract.notional * 10_000.0 * (
        252.0 * np.mean(np.diff(np.log(all_prices)) ** 2) - contract.strike_vol**2
    )
    rows.append(
        _result(
            instrument="Variance Swap", model="settlement",
            pricing_engine="lifecycle", test_category=TestCategory.LIFECYCLE,
            benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
            reference_methodology="deterministic 252-return lifecycle settlement",
            production_result=contract.settle(all_prices),
            reference_result=settlement_reference, absolute_tolerance=2e-9,
            numerical_resolution={"returns": 252},
        )
    )

    rate, vol, dividend = 0.03, 0.24, 0.01
    dt = 1.0 / 252.0
    drift = rate - dividend - 0.5 * vol * vol
    discrete_reference = 252.0 * (vol * vol * dt + (drift * dt) ** 2)
    production_fair = contract.fair_variance(rate, vol, dividend)
    rows.append(
        _result(
            instrument="Variance Swap", model="equally spaced GBM",
            pricing_engine="discrete fair variance", test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="E[r^2]=sigma^2 dt + mu^2 dt^2",
            production_result=production_fair,
            reference_result=discrete_reference, absolute_tolerance=2e-16,
        )
    )
    mc = contract.price_mc(rate, vol, dividend, paths=paths, seed=seed)
    rows.append(
        _result(
            instrument="Variance Swap", model="equally spaced GBM",
            pricing_engine="noncentral chi-square Monte Carlo",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="discrete fair-variance expectation",
            production_result=mc.fair_variance, reference_result=discrete_reference,
            absolute_tolerance=4.0 * mc.standard_error,
            standard_error=mc.standard_error, confidence_interval=mc.ci95,
            random_seed=seed, numerical_resolution={"paths": paths},
        )
    )

    spot = 100.0
    forward, strikes, premiums = contract.flat_strip(spot, rate, vol, dividend)
    production_strip = contract.strip_variance(forward, rate, strikes, premiums)
    trapezoid_reference = float(
        2.0
        * np.trapezoid(premiums / strikes**2, strikes)
        / (exp(-rate) * 1.0)
    )
    rows.extend([
        _result(
            instrument="Variance Swap", model="flat-vol option strip",
            pricing_engine="OTM strip integration", test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="independent trapezoid integration of supplied premiums",
            production_result=production_strip, reference_result=trapezoid_reference,
            absolute_tolerance=5e-15,
            numerical_resolution={"strikes": len(strikes), "range": "production flat strip"},
        ),
        _result(
            instrument="Variance Swap", model="flat-vol limit",
            pricing_engine="OTM strip integration",
            test_category=TestCategory.CONVERGENCE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology=(
                "truncated flat Black-Scholes strip versus discrete fair variance"
            ),
            production_result=production_strip, reference_result=vol * vol,
            absolute_tolerance=1.5e-5,
            explanation="Dense symmetric tails make truncation error small.",
            metadata={"discrete_fair_variance": discrete_reference},
        ),
    ])
    return rows


def validate_phase2_path_products() -> list[ValidationResult]:
    """Run the five requested Phase 2 validators at their default fixture level.

    The public fixture level is deterministic and fast enough for routine
    service registration: Asian 40k paths, lookback 60k, basket 80k, variance
    60k, while barrier and lifecycle checks are analytic. The underlying
    validators accept ``paths`` and ``seed`` arguments for extended runs.
    """
    return (
        validate_asian()
        + validate_barrier()
        + validate_lookback()
        + validate_basket()
        + validate_variance_swap()
    )


def run_validations() -> list[ValidationResult]:
    """Registry-compatible no-argument entry point."""
    return validate_phase2_path_products()
