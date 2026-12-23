"""Independent deterministic-path validation for autocallable instruments."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, sqrt
from time import perf_counter
from typing import Any

import numpy as np

from derivpricing.instruments.equity.autocallable import Autocallable

from .schema import BenchmarkStrength, TestCategory, ValidationResult


@dataclass(frozen=True)
class AutocallPathResult:
    cashflows: tuple[tuple[float, float, float], ...]
    coupon_pv: float
    principal_pv: float
    price: float
    autocalled: bool
    call_date: int | None
    maturity_reached: bool
    terminal_loss: bool
    life_years: float
    coupon_annuity: float
    fair_coupon: float | None


def _path_result(
    instrument: Autocallable,
    levels: np.ndarray,
    rate: float,
) -> AutocallPathResult:
    alive = True
    hit = instrument.already_hit
    arrears = instrument.missed_coupons
    coupon_pv = principal_pv = 0.0
    coupon_annuity = 0.0
    rows: list[tuple[float, float, float]] = []
    call_date = None
    terminal_loss = False
    life_years = 0.0
    observation_index = 0
    monitor_dates = tuple(instrument._dates())

    for level_value, day in zip(levels, monitor_dates, strict=True):
        worst = float(level_value)
        final = day == instrument.observation_days[-1]
        if alive and (final or instrument.monitoring != "maturity"):
            hit = hit or worst <= instrument.knock_in
        if day != instrument.observation_days[observation_index]:
            continue

        eligible = alive and worst >= instrument.coupon_barrier
        paid_units = arrears + 1 if eligible else 0
        if instrument.memory:
            arrears = 0 if eligible else arrears + int(alive)
        discount = exp(-rate * day / 365.0)
        coupon = instrument.notional * instrument.coupon * paid_units
        coupon_pv += discount * coupon
        coupon_annuity += instrument.notional * paid_units * discount

        principal = 0.0
        redeemed = False
        if alive and final:
            redeemed = True
            principal = instrument.notional
            if hit and worst < 1.0:
                principal *= worst
                terminal_loss = True
        elif (
            alive
            and observation_index + 1 >= instrument.first_call
            and worst >= instrument.call_barrier[observation_index]
        ):
            redeemed = True
            principal = instrument.notional
            call_date = day

        principal_pv += discount * principal
        if redeemed:
            life_years = day / 365.0
        rows.append((float(day), coupon, principal))
        if redeemed:
            alive = False
            observation_index += 1
            break
        observation_index += 1

    fair_coupon = (
        (instrument.notional - principal_pv) / coupon_annuity
        if coupon_annuity > 0.0
        else None
    )

    return AutocallPathResult(
        tuple(rows),
        coupon_pv,
        principal_pv,
        coupon_pv + principal_pv,
        call_date is not None,
        call_date,
        call_date is None,
        terminal_loss,
        life_years,
        coupon_annuity,
        fair_coupon,
    )


def independent_autocall_paths(
    instrument: Autocallable,
    performance_paths: Any,
    rate: float,
) -> tuple[AutocallPathResult, ...]:
    """Calculate one result per path, with independent scalar cash-flow logic."""
    levels = np.asarray(performance_paths, dtype=float)
    expected = len(tuple(instrument._dates()))
    if levels.ndim != 2 or levels.shape[1] != expected:
        raise ValueError(f"performance_paths must have shape (paths, {expected})")
    if not levels.size or not np.isfinite(levels).all() or np.any(levels < 0):
        raise ValueError("performance_paths must contain finite nonnegative ratios")
    return tuple(_path_result(instrument, row, rate) for row in levels)


def _result(
    instrument: Autocallable,
    metric: str,
    production: float,
    reference: float,
    absolute_tolerance: float = 1e-10,
    **kwargs: Any,
) -> ValidationResult:
    category = kwargs.pop("test_category", TestCategory.LIFECYCLE)
    return ValidationResult.from_values(
        instrument="autocallable",
        model="independent scalar path cash flows",
        pricing_engine="deterministic common paths",
        test_category=category,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology=f"path-by-path cash-flow reconstruction: {metric}",
        production_result=float(production),
        reference_result=float(reference),
        absolute_tolerance=absolute_tolerance,
        input_parameters={
            "observation_days": instrument.observation_days,
            "coupon": instrument.coupon,
            "memory": instrument.memory,
            "monitoring": instrument.monitoring,
        },
        **kwargs,
    )


def validate_autocallable_paths(
    instrument: Autocallable,
    performance_paths: Any,
    rate: float,
) -> list[ValidationResult]:
    """Compare production path aggregation against a common-path benchmark."""
    started = perf_counter()
    levels = np.asarray(performance_paths, dtype=float)
    expected = len(tuple(instrument._dates()))
    if levels.ndim != 2 or levels.shape[1] != expected:
        raise ValueError(f"performance_paths must have shape (paths, {expected})")
    if levels.shape[0] < 2:
        raise ValueError("at least two paths are required for aggregation")
    references = independent_autocall_paths(instrument, levels, rate)
    production = instrument._evaluate(
        (levels[:, index] for index in range(expected)),
        levels.shape[0],
        rate,
    )
    path_prices = np.asarray([item.price for item in references])
    reference_price = float(path_prices.mean())
    standard_error = (
        float(path_prices.std(ddof=1) / sqrt(len(references)))
        if np.ptp(path_prices)
        else 0.0
    )
    call_probabilities = tuple(
        sum(item.call_date == day for item in references) / len(references)
        for day in instrument.observation_days[:-1]
    )
    results = [
        _result(instrument, "price", production.price, reference_price),
        _result(
            instrument,
            "coupon_pv",
            production.coupon_pv,
            sum(item.coupon_pv for item in references) / len(references),
        ),
        _result(
            instrument,
            "principal_pv",
            production.principal_pv,
            sum(item.principal_pv for item in references) / len(references),
        ),
        _result(
            instrument,
            "maturity_probability",
            production.maturity_probability,
            sum(item.maturity_reached for item in references) / len(references),
            test_category=TestCategory.STATISTICAL,
        ),
        _result(
            instrument,
            "loss_probability",
            production.loss_probability,
            sum(item.terminal_loss for item in references) / len(references),
            test_category=TestCategory.STATISTICAL,
        ),
        _result(
            instrument,
            "expected_life_years",
            production.expected_life_years,
            sum(item.life_years for item in references) / len(references),
        ),
    ]
    for index, (actual, reference) in enumerate(
        zip(production.call_probabilities, call_probabilities, strict=True)
    ):
        results.append(
            _result(
                instrument,
                f"call_probability[{index}]",
                actual,
                reference,
                test_category=TestCategory.STATISTICAL,
            )
        )
    results.append(
        _result(
            instrument,
            "standard_error",
            production.standard_error,
            standard_error,
            standard_error=standard_error,
        )
    )
    annuity = sum(item.coupon_annuity for item in references) / len(references)
    if annuity > 0.0 and production.fair_coupon is not None:
        principal_mean = sum(item.principal_pv for item in references) / len(references)
        fair_coupon = (instrument.notional - principal_mean) / annuity
        results.append(
            _result(
                instrument,
                "fair_coupon",
                production.fair_coupon,
                fair_coupon,
                absolute_tolerance=1e-12,
                test_category=TestCategory.CALIBRATION,
            )
        )
    elapsed_ms = (perf_counter() - started) * 1000.0
    return [
        ValidationResult.from_values(
            instrument=row.instrument,
            model=row.model,
            pricing_engine=row.pricing_engine,
            test_category=row.test_category,
            benchmark_strength=row.benchmark_strength,
            reference_methodology=row.reference_methodology,
            production_result=row.production_result,
            reference_result=row.reference_result,
            absolute_tolerance=row.absolute_tolerance,
            relative_tolerance=row.relative_tolerance,
            standard_error=row.standard_error,
            confidence_interval=row.confidence_interval,
            runtime_ms=elapsed_ms,
            explanation=row.explanation,
            status=row.status,
            market_snapshot_id=row.market_snapshot_id,
            input_parameters=row.input_parameters,
            random_seed=None,
            numerical_resolution={"paths": len(levels)},
            metadata={"metric": row.reference_methodology.rsplit(": ", 1)[-1]},
        )
        for row in results
    ]


validate_autocallable = validate_autocallable_paths


DEFAULT_PERFORMANCE_PATHS = (
    (1.15, 1.08, 1.03),
    (0.95, 0.85, 0.78),
    (0.70, 0.55, 0.90),
    (0.79, 1.05, 0.68),
)
DEFAULT_INSTRUMENT = Autocallable(
    (100.0,),
    (91, 182, 365),
    0.02,
    coupon_barrier=0.80,
    knock_in=0.60,
    memory=True,
    notional=1000.0,
    monitoring="observation",
)


def run_validations() -> list[ValidationResult]:
    """Run the fast deterministic common-path validation fixture.

    The fixture intentionally covers first-observation call, coupon memory,
    knock-in, recovery and repeated/maturity redemption cash flows. Extended
    validation is available by supplying any path matrix to
    :func:`validate_autocallable_paths`.
    """
    return validate_autocallable_paths(
        DEFAULT_INSTRUMENT, DEFAULT_PERFORMANCE_PATHS, 0.03
    )
