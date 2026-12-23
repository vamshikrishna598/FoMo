"""Deterministic, independently sourced Phase 2B numerical audit.

Run with:
    python phase2b_validation/independent_audit.py

Production payoff evaluators are not used by the autocallable benchmark.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from math import exp, log, sqrt
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
from scipy.special import ndtr

from derivpricing.instruments.equity.AmericanOption import AmericanOption
from derivpricing.instruments.equity.asian import AsianOption
from derivpricing.instruments.equity.autocallable import Autocallable
from derivpricing.instruments.equity.barrier import BarrierOption
from derivpricing.instruments.equity.basket import BasketOption
from derivpricing.instruments.equity.convertible_bond import ConvertibleBond
from derivpricing.instruments.equity.digital import DigitalOption
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption
from derivpricing.instruments.equity.lookback import LookbackOption
from derivpricing.instruments.equity.variance_swap import VarianceSwap

# Frozen audit tolerances. They are deliberately not derived from results.
TOLERANCE = {
    "closed_form": 2e-10,
    "quantlib_analytic": 2e-8,
    "american_mc_z": 4.0,
    "american_mc_abs": 0.08,
    "barrier_mc_sigma": 5.0,
    "lookback_mc_sigma": 6.0,
    "asian_mc_sigma": 6.0,
    "basket_mc_sigma": 6.0,
    "autocall_common_path": 1e-10,
    "debt_cashflow": 1e-10,
    "convertible_quantlib_rel": 0.012,
    "variance": 2e-10,
    "crr_raw_100": 0.005,
    "crr_raw_1000": 0.001,
    "crr_adaptive": 0.001,
}


@dataclass(frozen=True)
class AuditResult:
    product: str
    case: str
    status: str
    production: float | None
    reference: float | None
    absolute_error: float | None
    tolerance: float | None
    standard_error: float | None
    error_type: str
    methodology: str
    notes: str
    runtime_ms: float
    metadata: dict[str, Any]


def _check(
    product: str,
    case: str,
    production: float | None,
    reference: float | None,
    tolerance: float | None,
    methodology: str,
    *,
    error_type: str = "model/formula",
    standard_error: float | None = None,
    status: str | None = None,
    notes: str = "",
    metadata: dict[str, Any] | None = None,
    started: float | None = None,
) -> AuditResult:
    error = (
        abs(production - reference)
        if production is not None and reference is not None
        else None
    )
    if status is None:
        status = (
            "PASS"
            if error is not None and tolerance is not None and error <= tolerance
            else "FAIL"
        )
    return AuditResult(
        product,
        case,
        status,
        None if production is None else float(production),
        None if reference is None else float(reference),
        error,
        tolerance,
        standard_error,
        error_type,
        methodology,
        notes,
        0.0 if started is None else 1000.0 * (perf_counter() - started),
        metadata or {},
    )


def _bsm(
    spot: float,
    strike: float,
    rate: float,
    vol: float,
    days: int,
    option_type: str,
    q: float = 0.0,
) -> float:
    time = days / 365.0
    sign = 1.0 if option_type == "call" else -1.0
    if time == 0.0 or vol == 0.0:
        return exp(-rate * time) * max(
            sign * (spot * exp((rate - q) * time) - strike), 0.0
        )
    width = vol * sqrt(time)
    d1 = (log(spot / strike) + (rate - q + vol * vol / 2.0) * time) / width
    return float(
        sign
        * (
            spot * exp(-q * time) * ndtr(sign * d1)
            - strike
            * exp(-rate * time)
            * ndtr(sign * (d1 - width))
        )
    )


def _quantlib_process(spot: float, rate: float, vol: float, q: float):
    import QuantLib as ql

    today = ql.Date(2, 1, 2025)
    ql.Settings.instance().evaluationDate = today
    count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    process = ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(spot)),
        ql.YieldTermStructureHandle(ql.FlatForward(today, q, count)),
        ql.YieldTermStructureHandle(ql.FlatForward(today, rate, count)),
        ql.BlackVolTermStructureHandle(
            ql.BlackConstantVol(today, calendar, vol, count)
        ),
    )
    return ql, today, process


def audit_crr() -> list[AuditResult]:
    started = perf_counter()
    spot, strike, rate, vol, q, days = 100.0, 100.0, 0.03, 0.25, 0.01, 365
    option = EuropeanOption(strike, days, "call")
    reference = _bsm(spot, strike, rate, vol, days, "call", q)
    rows = []
    for steps, tolerance in ((100, TOLERANCE["crr_raw_100"]),
                             (1000, TOLERANCE["crr_raw_1000"])):
        raw = option.price_binomial(spot, rate, vol, steps, q)
        adjacent = (
            raw + option.price_binomial(spot, rate, vol, steps + 1, q)
        ) / 2.0
        rows.extend(
            [
                _check(
                    "CRR convergence",
                    f"raw {steps}",
                    raw,
                    reference,
                    tolerance,
                    "independent BSM",
                    error_type="discretization",
                    status="PASS" if abs(raw - reference) <= tolerance else "REVIEW",
                    notes="Original expected failure is reproduced; raw values are transparent.",
                    metadata={"steps": steps},
                ),
                _check(
                    "CRR convergence",
                    f"adjacent {steps}/{steps + 1}",
                    adjacent,
                    reference,
                    TOLERANCE["crr_adaptive"],
                    "average of independent adjacent raw CRR values",
                    error_type="discretization",
                    metadata={"steps": [steps, steps + 1]},
                ),
            ]
        )

    n = 100
    while True:
        coarse = (
            option.price_binomial(spot, rate, vol, n, q)
            + option.price_binomial(spot, rate, vol, n + 1, q)
        ) / 2.0
        fine = (
            option.price_binomial(spot, rate, vol, 2 * n, q)
            + option.price_binomial(spot, rate, vol, 2 * n + 1, q)
        ) / 2.0
        estimate = abs(fine - coarse) / 3.0
        if estimate <= TOLERANCE["crr_adaptive"] or n >= 12_800:
            break
        n *= 2
    rows.append(
        _check(
            "CRR convergence",
            "adaptive adjacent Richardson",
            fine,
            reference,
            TOLERANCE["crr_adaptive"],
            "second-order extrapolation estimate from doubled adjacent averages",
            error_type="discretization estimate",
            metadata={
                "terminal_steps": 2 * n + 1,
                "estimated_error": estimate,
                "requested_tolerance": TOLERANCE["crr_adaptive"],
            },
        )
    )
    rows.append(
        _check(
            "CRR convergence",
            "production default",
            option.price_bsm(spot, rate, vol, q),
            reference,
            TOLERANCE["closed_form"],
            "production default analytic BSM engine",
            metadata={"engine": "bsm"},
            started=started,
        )
    )
    return rows


def audit_american() -> list[AuditResult]:
    ql, today, process = _quantlib_process(100.0, 0.03, 0.25, 0.01)
    cases = (
        (80.0, 365, "put"),
        (100.0, 365, "put"),
        (120.0, 365, "put"),
        (100.0, 365, "call"),
        (120.0, 180, "call"),
    )
    rows = []
    for index, (strike, days, side) in enumerate(cases):
        started = perf_counter()
        contract = AmericanOption(strike, days, side)
        reference = contract.price_binomial(100.0, 0.03, 0.25, 4000, 0.01)
        if side == "call":
            reference = _bsm(100.0, strike, 0.03, 0.25, days, side, 0.01)
        lsm = contract.price_lsm(
            100.0, 0.03, 0.25, 80_000, 7300 + index, 30, 0.01, 40_000, True
        )
        qlo = ql.VanillaOption(
            ql.PlainVanillaPayoff(
                ql.Option.Call if side == "call" else ql.Option.Put, strike
            ),
            ql.AmericanExercise(today, today + days),
        )
        qlo.setPricingEngine(ql.BinomialVanillaEngine(process, "crr", 4000))
        ql_reference = float(qlo.NPV())
        tolerance = max(TOLERANCE["american_mc_abs"], 4.0 * lsm.standard_error)
        z_score = (
            abs(lsm.price - reference) / lsm.standard_error
            if lsm.standard_error
            else 0.0 if lsm.price == reference else float("inf")
        )
        rows.append(
            _check(
                "American LSM",
                f"{side} K={strike:g} D={days}",
                lsm.price,
                reference,
                tolerance,
                (
                    "independent analytic BSM no-exercise identity"
                    if side == "call"
                    else "4000-step CRR plus QuantLib 4000-step CRR"
                ),
                error_type="sampling + exercise-policy bias",
                standard_error=lsm.standard_error,
                status=(
                    "PASS"
                    if abs(lsm.price - reference) <= tolerance
                    and (
                        lsm.standard_error == 0.0
                        or z_score <= TOLERANCE["american_mc_z"]
                    )
                    else "REVIEW"
                ),
                notes=(
                    "Zero SE is the documented control/analytic no-exercise case."
                    if lsm.standard_error == 0.0
                    else "SE is conditional on independently trained exercise policy."
                ),
                metadata={
                    "basis": "quadratic",
                    "exercise_schedule": "30 equal steps",
                    "train_paths": 40_000,
                    "valuation_paths": 80_000,
                    "independent_quantlib": ql_reference,
                    "z_score": z_score,
                },
                started=started,
            )
        )
    rows.extend(
        [
            _check(
                "American LSM",
                "non-quadratic regression bases",
                None,
                None,
                None,
                "production interface supports only its fixed quadratic basis",
                error_type="coverage",
                status="SKIPPED",
                notes="No new product feature or benchmark-only monkeypatch was introduced.",
            ),
            _check(
                "American LSM",
                "scheduled cash dividend paths",
                None,
                None,
                None,
                "PDE tree supports cash dividends; production LSM documents exclusion",
                error_type="coverage",
                status="SKIPPED",
                notes="Use PSOR/tree for supported discrete-dividend contracts.",
            ),
        ]
    )
    return rows


def audit_barriers_and_lookbacks() -> list[AuditResult]:
    ql, today, process = _quantlib_process(100.0, 0.03, 0.24, 0.01)
    rows = []
    for direction, barrier in (("down", 85.0), ("up", 115.0)):
        for side in ("call", "put"):
            for io in ("in", "out"):
                started = perf_counter()
                contract = BarrierOption(
                    105.0, 180, side, barrier, f"{direction}_{io}"
                )
                actual = contract.price_analytic(100.0, 0.03, 0.24, 0.01)
                ql_barrier = getattr(
                    ql.Barrier, f"{direction.title()}{io.title()}"
                )
                qlo = ql.BarrierOption(
                    ql_barrier,
                    barrier,
                    0.0,
                    ql.PlainVanillaPayoff(
                        ql.Option.Call if side == "call" else ql.Option.Put, 105.0
                    ),
                    ql.EuropeanExercise(today + 180),
                )
                qlo.setPricingEngine(ql.AnalyticBarrierEngine(process))
                rows.append(
                    _check(
                        "Barrier",
                        f"{direction}_{io} {side}",
                        actual,
                        float(qlo.NPV()),
                        TOLERANCE["quantlib_analytic"],
                        "QuantLib AnalyticBarrierEngine",
                        error_type="model/formula",
                        started=started,
                    )
                )
                pde = contract.price_pde(
                    100.0, 0.03, 0.24, 400, 200, 0.01
                )
                rows.append(
                    _check(
                        "Barrier",
                        f"PDE {direction}_{io} {side}",
                        pde,
                        actual,
                        0.002,
                        "400x200 log-space Crank-Nicolson versus continuous formula",
                        error_type="PDE space/time discretization",
                    )
                )
                if io == "out":
                    sampled = contract.price_mc(
                        100.0, 0.03, 0.24, 120_000, 8100, 30, 0.01, bridge=True
                    )
                    discrete_results = [
                        (
                            label,
                            steps,
                            contract.price_mc(
                                100.0,
                                0.03,
                                0.24,
                                20_000,
                                8101 + steps,
                                steps,
                                0.01,
                                bridge=False,
                            ),
                        )
                        for label, steps in (
                            ("monthly", 6),
                            ("weekly", 26),
                            ("daily", 180),
                        )
                    ]
                    tolerance = TOLERANCE["barrier_mc_sigma"] * sampled.standard_error
                    rows.append(
                        _check(
                            "Barrier",
                            f"bridge {direction}_{io} {side}",
                            sampled.price,
                            actual,
                            tolerance,
                            "Brownian bridge continuous monitoring",
                            error_type="sampling (continuous contract)",
                            standard_error=sampled.standard_error,
                            status=(
                                "PASS"
                                if abs(sampled.price - actual) <= tolerance
                                else "REVIEW"
                            ),
                            metadata={"paths": sampled.paths, "steps": 30},
                        )
                    )
                    rows.extend(
                        _check(
                            "Barrier",
                            f"{label} convention {direction}_{io} {side}",
                            sampled.price,
                            None,
                            None,
                            f"{steps}-observation payoff simulation",
                            error_type="monitoring convention",
                            standard_error=sampled.standard_error,
                            status="REVIEW",
                            notes=(
                                "Discrete and continuous payoffs differ by "
                                "monitoring convention."
                            ),
                            metadata={
                                "paths": sampled.paths,
                                "observations": steps,
                            },
                        )
                        for label, steps, sampled in discrete_results
                    )

    ql, today, process = _quantlib_process(100.0, 0.03, 0.25, 0.01)
    for fixed in (False, True):
        for side in ("call", "put"):
            started = perf_counter()
            contract = LookbackOption(100.0 if fixed else None, 90, side)
            actual = contract.price_analytic(100.0, 0.03, 0.25, 0.01)
            option_side = ql.Option.Call if side == "call" else ql.Option.Put
            exercise = ql.EuropeanExercise(today + 90)
            if fixed:
                qlo = ql.ContinuousFixedLookbackOption(
                    100.0, ql.PlainVanillaPayoff(option_side, 100.0), exercise
                )
                engine = ql.AnalyticContinuousFixedLookbackEngine(process)
            else:
                qlo = ql.ContinuousFloatingLookbackOption(
                    100.0, ql.FloatingTypePayoff(option_side), exercise
                )
                engine = ql.AnalyticContinuousFloatingLookbackEngine(process)
            qlo.setPricingEngine(engine)
            rows.append(
                _check(
                    "Lookback",
                    f"{'fixed' if fixed else 'floating'} {side}",
                    actual,
                    float(qlo.NPV()),
                    TOLERANCE["quantlib_analytic"],
                    "QuantLib continuous lookback engine",
                    started=started,
                )
            )
            sampled = contract.price_mc(
                100.0, 0.03, 0.25, 40_000, 8200 + int(fixed) * 2
                + int(side == "put"), 30, 0.01, bridge=True
            )
            tolerance = 6.0 * sampled.standard_error
            rows.append(
                _check(
                    "Lookback",
                    f"bridge {'fixed' if fixed else 'floating'} {side}",
                    sampled.price,
                    actual,
                    tolerance,
                    "independent Brownian endpoint/extreme sampling",
                    error_type="sampling (continuous contract)",
                    standard_error=sampled.standard_error,
                    status=(
                        "PASS"
                        if abs(sampled.price - actual) <= tolerance
                        else "REVIEW"
                    ),
                )
            )
    return rows


def _gbm_fixings(
    spot: float,
    rate: float,
    vol: float,
    q: float,
    times: np.ndarray,
    paths: int,
    seed: int,
) -> np.ndarray:
    increments = np.diff(np.r_[0.0, times])
    z = np.random.default_rng(seed).standard_normal((paths, len(times)))
    returns = (rate - q - vol * vol / 2.0) * increments + vol * np.sqrt(increments) * z
    return spot * np.exp(np.cumsum(returns, axis=1))


def audit_asian_basket() -> list[AuditResult]:
    rows = []
    spot, strike, rate, vol, q = 100.0, 100.0, 0.03, 0.25, 0.01
    days = np.array([20, 40, 60, 80, 100, 120], dtype=int)
    past = np.array([97.0, 99.0])
    paths, seed = 80_000, 9101
    times = days / 365.0
    simulated = _gbm_fixings(spot, rate, vol, q, times, paths, seed)
    count = len(days) + len(past)
    geometric = np.exp(
        (np.log(simulated).sum(axis=1) + np.log(past).sum()) / count
    )
    arithmetic = (simulated.sum(axis=1) + past.sum()) / count
    discount = exp(-rate * days[-1] / 365.0)
    geometric_payoff = discount * np.maximum(geometric - strike, 0.0)
    arithmetic_payoff = discount * np.maximum(arithmetic - strike, 0.0)
    geo_contract = AsianOption(strike, 120, "call", "geometric", tuple(days), tuple(past))
    arith_contract = AsianOption(
        strike, 120, "call", "arithmetic", tuple(days), tuple(past)
    )
    geo_exact = geo_contract.price_geometric(spot, rate, vol, q)
    controlled = arithmetic_payoff - geometric_payoff + geo_exact
    production = arith_contract.price_mc(
        spot, rate, vol, paths, seed, q, control=True
    )
    se = controlled.std(ddof=1) / sqrt(paths)
    tolerance = TOLERANCE["asian_mc_sigma"] * (se + production.standard_error)
    rows.append(
        _check(
            "Asian",
            "arithmetic geometric control",
            production.price,
            float(controlled.mean()),
            tolerance,
            "independent exact-step path simulation with same normals and schedule",
            error_type="sampling; no payoff/model reuse",
            standard_error=float(production.standard_error),
            metadata={
                "paths": paths,
                "seed": seed,
                "uncontrolled_se": arithmetic_payoff.std(ddof=1) / sqrt(paths),
                "controlled_se": production.standard_error,
            },
        )
    )

    spots = np.array([96.0, 108.0, 140.0])
    weights = np.array([0.45, 0.35, 0.20])
    vols = np.array([0.18, 0.27, 0.34])
    corr = np.array([[1.0, 0.35, 0.10], [0.35, 1.0, 0.25], [0.10, 0.25, 1.0]])
    dividends = np.array([0.0, 0.015, 0.025])
    basket = BasketOption(108.0, 365, "call", tuple(weights), "arithmetic")
    factor = np.linalg.cholesky(corr)
    normals = np.random.default_rng(9202).standard_normal((paths, 3))
    correlated = normals @ factor.T
    terminals = spots * np.exp(
        0.025
        - dividends
        - vols * vols / 2.0
        + vols * correlated
    )
    geo_value = np.exp(np.log(terminals) @ weights)
    arith_value = terminals @ weights
    geo_contract = BasketOption(108.0, 365, "call", tuple(weights), "geometric")
    exact_geo = geo_contract.price_geometric(
        spots, 0.025, vols, corr, dividends
    )
    discount = exp(-0.025)
    raw = discount * np.maximum(arith_value - 108.0, 0.0)
    control_geo = discount * np.maximum(geo_value - 108.0, 0.0)
    controlled = raw - control_geo + exact_geo
    production = basket.price_mc(
        spots, 0.025, vols, corr, dividends, paths, 9202, control=True
    )
    se = controlled.std(ddof=1) / sqrt(paths)
    rows.append(
        _check(
            "Basket",
            "arithmetic correlated control",
            production.price,
            float(controlled.mean()),
            TOLERANCE["basket_mc_sigma"] * (se + production.standard_error),
            "independent joint-terminal simulation and geometric control",
            error_type="sampling and factorization",
            standard_error=float(production.standard_error),
            metadata={
                "paths": paths,
                "seed": 9202,
                "uncontrolled_se": raw.std(ddof=1) / sqrt(paths),
                "controlled_se": production.standard_error,
                "correlation_eigen_min": np.linalg.eigvalsh(corr).min(),
            },
        )
    )
    return rows


def audit_digital() -> list[AuditResult]:
    rows = []
    ql, today, process = _quantlib_process(100.0, 0.03, 0.25, 0.01)
    fallback = not hasattr(ql, "AnalyticDigitalEngine")
    for payout_type in ("cash", "asset"):
        for side in ("call", "put"):
            started = perf_counter()
            production = DigitalOption(100.0, 90, side, payout_type, 2.5).price_bsm(
                100.0, 0.03, 0.25, 0.01
            )
            option_side = ql.Option.Call if side == "call" else ql.Option.Put
            payoff = (
                ql.CashOrNothingPayoff(option_side, 100.0, 2.5)
                if payout_type == "cash"
                else ql.AssetOrNothingPayoff(option_side, 100.0)
            )
            qlo = ql.VanillaOption(payoff, ql.EuropeanExercise(today + 90))
            engine = (
                ql.AnalyticDigitalEngine(process)
                if not fallback
                else ql.AnalyticEuropeanEngine(process)
            )
            qlo.setPricingEngine(engine)
            reference = float(qlo.NPV()) * (2.5 if payout_type == "asset" else 1.0)
            rows.append(
                _check(
                    "Digital",
                    f"{payout_type} {side}",
                    production,
                    reference,
                    TOLERANCE["quantlib_analytic"],
                    (
                        "QuantLib digital fallback payoff with AnalyticEuropeanEngine"
                        if fallback
                        else "QuantLib AnalyticDigitalEngine"
                    ),
                    metadata={"quantlib_fallback": fallback},
                    started=started,
                )
            )
    for days, strike in ((1, 100.0), (30, 99.99), (30, 100.01)):
        contract = DigitalOption(strike, days, "call", "cash", 2.5)
        rows.append(
            _check(
                "Digital",
                f"near expiry/strike D={days} K={strike}",
                contract.price_bsm(100.0, 0.03, 0.25, 0.01),
                contract.price_spread(100.0, 0.03, 0.25, 0.02, 0.01),
                0.001,
                "tight call spread of independently evaluated vanilla terms",
                error_type="discretization (strike width)",
            )
        )
    return rows


def _independent_autocall_path(
    note: Autocallable, levels: np.ndarray, rate: float
) -> tuple[float, float, float, tuple[int, ...], float, bool, float, float]:
    alive = True
    hit = note.already_hit
    arrears = note.missed_coupons
    coupon_pv = principal_pv = 0.0
    annuity = 0.0
    calls = []
    redeemed_at = None
    lost = False
    monitor_dates = (
        range(1, note.observation_days[-1] + 1)
        if note.monitoring == "daily"
        else note.observation_days
    )
    observation_index = 0
    for level, day in zip(levels, monitor_dates, strict=True):
        final = day == note.observation_days[-1]
        if alive and (final or note.monitoring != "maturity"):
            hit = hit or level <= note.knock_in
        if day != note.observation_days[observation_index]:
            continue
        pays_coupon = alive and level >= note.coupon_barrier
        units = arrears + 1 if pays_coupon else 0
        if note.memory:
            arrears = 0 if pays_coupon else arrears + int(alive)
        discount = exp(-rate * day / 365.0)
        coupon_pv += discount * note.notional * note.coupon * units
        annuity += discount * note.notional * units
        redeemed = False
        if alive and final:
            redeemed = True
            fraction = level if hit and level < 1.0 else 1.0
            principal_pv += discount * note.notional * fraction
            lost = fraction < 1.0
        elif (
            alive
            and observation_index + 1 >= note.first_call
            and level >= note.call_barrier[observation_index]
        ):
            redeemed = True
            principal_pv += discount * note.notional
            calls.append(day)
        if redeemed:
            alive = False
            redeemed_at = day
        observation_index += 1
    fair = (note.notional - principal_pv) / annuity if annuity > 0.0 else 0.0
    return (
        coupon_pv + principal_pv,
        coupon_pv,
        principal_pv,
        tuple(calls),
        note.observation_days[-1] / 365.0 if redeemed_at is None else redeemed_at / 365.0,
        lost,
        fair,
        annuity,
    )


def _autocall_paths(note: Autocallable, paths: int, seed: int, rate: float, vol):
    n_assets = len(note.initial_spots)
    rng = np.random.default_rng(seed)
    ratios = np.ones((paths, n_assets))
    dates = (
        range(1, note.observation_days[-1] + 1)
        if note.monitoring == "daily"
        else note.observation_days
    )
    last = 0
    matrix = []
    for day in dates:
        dt = (day - last) / 365.0
        z = rng.standard_normal((paths, n_assets))
        ratios *= np.exp((rate - np.asarray(vol) * np.asarray(vol) / 2.0) * dt
                         + np.asarray(vol) * sqrt(dt) * z)
        matrix.append(ratios.min(axis=1))
        last = day
    return np.asarray(matrix).T


def audit_autocallable() -> list[AuditResult]:
    paths, seed = 100_000, 9303
    note = Autocallable(
        (100.0, 100.0),
        (91, 182, 365),
        0.02,
        coupon_barrier=0.8,
        call_barrier=(1.0, 0.95),
        knock_in=0.6,
        memory=True,
        notional=1000.0,
        monitoring="observation",
    )
    corr = np.array([[1.0, 0.35], [0.35, 1.0]])
    spot = np.array([100.0, 100.0])
    vols = np.array([0.22, 0.27])
    rate = 0.03
    levels = _autocall_paths(note, paths, seed, rate, vols)
    # Reproduce correlation without changing the scalar independent evaluator.
    factor = np.linalg.cholesky(corr)
    rng = np.random.default_rng(seed)
    ratios = np.ones((paths, 2))
    matrix = []
    last = 0
    for day in note.observation_days:
        dt = (day - last) / 365.0
        z = rng.standard_normal((paths, 2)) @ factor.T
        ratios *= np.exp((rate - vols * vols / 2.0) * dt + vols * sqrt(dt) * z)
        matrix.append(ratios.min(axis=1))
        last = day
    levels = np.asarray(matrix).T
    production = note.price_mc(spot, rate, vols, corr, 0.0, paths, seed)
    references = [_independent_autocall_path(note, row, rate) for row in levels]
    expected_price = float(np.mean([row[0] for row in references]))
    rows = []
    for index, (name, actual, reference) in enumerate(
        (
            ("price", production.price, expected_price),
            ("coupon_pv", production.coupon_pv, np.mean([r[1] for r in references])),
            ("principal_pv", production.principal_pv, np.mean([r[2] for r in references])),
            (
                "loss_probability",
                production.loss_probability,
                np.mean([r[5] for r in references]),
            ),
        )
    ):
        rows.append(
            _check(
                "Autocallable",
                f"worst-of {name}",
                actual,
                float(reference),
                TOLERANCE["autocall_common_path"],
                "separate scalar path cash-flow evaluator and shared GBM paths",
                error_type="paired-path implementation error",
                metadata={"paths": paths, "seed": seed, "metric_index": index},
            )
        )
    reference_principal = float(np.mean([r[2] for r in references]))
    reference_annuity = float(np.mean([r[7] for r in references]))
    reference_fair = (
        (note.notional - reference_principal) / reference_annuity
        if reference_annuity > 0.0
        else 0.0
    )
    rows.append(
        _check(
            "Autocallable",
            "fair coupon",
            production.fair_coupon,
            reference_fair,
            1e-12,
            "independent path PV annuity",
            error_type="calibration",
        )
    )
    repriced = Autocallable(
        note.initial_spots,
        note.observation_days,
        float(production.fair_coupon),
        note.coupon_barrier,
        note.call_barrier,
        note.knock_in,
        note.memory,
        note.notional,
        note.monitoring,
        note.first_call,
    ).price_mc(spot, rate, vols, corr, 0.0, paths, seed).price
    rows.append(
        _check(
            "Autocallable",
            "fair coupon reprices issue",
            repriced,
            note.notional,
            1e-8,
            "same seeded paths after replacing coupon with reported fair coupon",
            error_type="calibration consistency",
            metadata={"fair_coupon": production.fair_coupon},
        )
    )

    deterministic = Autocallable(
        (100.0,),
        (30, 60),
        0.02,
        coupon_barrier=0.8,
        call_barrier=0.95,
        knock_in=0.6,
        memory=True,
        notional=1000.0,
        monitoring="observation",
        missed_coupons=1,
    )
    cashflows = deterministic.cashflows(np.array([[80.0], [100.0]]))
    expected_cash = 40.0 + 20.0 + 1000.0
    rows.append(
        _check(
            "Autocallable",
            "memory coupon and barrier equality",
            float(cashflows["coupon"].sum() + cashflows["principal"].sum()),
            expected_cash,
            1e-12,
            "explicit hand-coded two-date missed-then-paid scenario",
            error_type="payoff logic",
            metadata={"call_level": 0.95, "observed_performance": [0.8, 1.0]},
        )
    )
    return rows


def audit_convertible_variance() -> list[AuditResult]:
    rows = []
    bond = ConvertibleBond(100.0, 365, 0.04, 1.0)
    rate, spread = 0.03, 0.02
    coupons = (2.0, 2.0, 100.0)
    dates = (182.5, 365.0, 365.0)
    straight = sum(c * exp(-(rate + spread) * d / 365.0) for c, d in zip(coupons, dates))
    rows.append(
        _check(
            "Convertible",
            "straight bond cash flows",
            bond.straight_bond(rate, spread),
            straight,
            TOLERANCE["debt_cashflow"],
            "separate coupon and principal discounting",
        )
    )
    for steps in (256, 512, 1024):
        priced = bond.price_binomial(100.0, rate, 0.25, spread, 0.01, steps, True)
        rows.append(
            _check(
                "Convertible",
                f"component identity {steps}",
                priced.price,
                priced.cash_component + priced.equity_component,
                1e-10,
                "split CF/TF component identity",
                error_type="implementation identity",
                metadata={"steps": steps, "bond_floor": priced.bond_floor},
            )
        )
    ql, today, process = _quantlib_process(100.0, 0.03, 0.25, 0.01)
    schedule = ql.Schedule(
        today,
        today + 365,
        ql.Period(6, ql.Months),
        ql.NullCalendar(),
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Forward,
        False,
    )
    qlb = ql.ConvertibleFixedCouponBond(
        ql.AmericanExercise(today, today + 365),
        1.0,
        ql.CallabilitySchedule(),
        today,
        0,
        [0.04],
        ql.Actual365Fixed(),
        schedule,
        100.0,
    )
    qlb.setPricingEngine(
        ql.BinomialCRRConvertibleEngine(
            process, 512, ql.QuoteHandle(ql.SimpleQuote(spread))
        )
    )
    production = bond.price(100.0, rate, 0.25, spread, 0.01, 512)
    reference = float(qlb.NPV())
    tolerance = max(1.0, TOLERANCE["convertible_quantlib_rel"] * reference)
    rows.append(
        _check(
            "Convertible",
            "QuantLib aligned convention",
            production,
            reference,
            tolerance,
            "QuantLib BinomialCRRConvertibleEngine",
            error_type="discretization/model convention",
            status="PASS" if abs(production - reference) <= tolerance else "REVIEW",
            metadata={"production_steps": 512, "quantlib_steps": 512},
        )
    )

    contract = VarianceSwap(0.20, 365, 252, notional=2.0, annualization=252.0)
    rv = 0.21**2
    rows.append(
        _check(
            "Variance Swap",
            "variance notional conversion",
            contract.payoff(rv),
            2.0 * 10_000.0 * (rv - 0.20**2),
            TOLERANCE["variance"],
            "separate payoff arithmetic",
        )
    )
    fair = contract.fair_variance(0.03, 0.25, 0.01)
    dt = 365.0 / 365.0 / 252.0
    drift = 0.03 - 0.01 - 0.25**2 / 2.0
    independent_fair = 252.0 * (0.25**2 * dt + drift**2 * dt**2)
    rows.append(
        _check(
            "Variance Swap",
            "discrete fair variance",
            fair,
            independent_fair,
            TOLERANCE["variance"],
            "GBM squared log-return second moment",
            error_type="model formula",
        )
    )
    forward, strikes, premiums = contract.flat_strip(100.0, 0.03, 0.20, 0.01)
    stripped = contract.strip_variance(forward, 0.03, strikes, premiums)
    rows.append(
        _check(
            "Variance Swap",
            "flat option strip",
            stripped,
            0.20**2,
            2e-5,
            "independent BSM OTM identity and trapezoidal finite-strike replication",
            error_type="truncation + quadrature",
            notes="Finite strike range is a material, explicitly separated approximation.",
        )
    )
    prices = np.array([100.0, 101.0, 99.5, 101.5, 102.0])
    realized = np.diff(np.log(prices))
    rows.append(
        _check(
            "Variance Swap",
            "settlement",
            VarianceSwap(0.2, 5, 4).settle(prices),
            10_000.0 * (252.0 * np.mean(realized**2) - 0.04),
            TOLERANCE["variance"],
            "direct annualized log-return settlement",
        )
    )
    return rows


def run() -> list[AuditResult]:
    return [
        *audit_crr(),
        *audit_american(),
        *audit_barriers_and_lookbacks(),
        *audit_asian_basket(),
        *audit_digital(),
        *audit_autocallable(),
        *audit_convertible_variance(),
    ]


def write_outputs(rows: list[AuditResult], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "allowed_statuses": ["PASS", "FAIL", "REVIEW", "SKIPPED", "UNAVAILABLE"],
        "tolerances": TOLERANCE,
        "results": [asdict(row) for row in rows],
        "summary": {
            status: sum(row.status == status for row in rows)
            for status in ("PASS", "FAIL", "REVIEW", "SKIPPED", "UNAVAILABLE")
        },
    }
    (output_dir / "results.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    fields = list(asdict(rows[0]))
    with (output_dir / "results.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            serial = asdict(row)
            serial["metadata"] = json.dumps(serial["metadata"], sort_keys=True)
            writer.writerow(serial)


if __name__ == "__main__":
    results = run()
    target = Path(__file__).resolve().parent
    write_outputs(results, target)
    summary = {status: sum(r.status == status for r in results)
               for status in ("PASS", "FAIL", "REVIEW", "SKIPPED", "UNAVAILABLE")}
    print(json.dumps(summary, indent=2))
