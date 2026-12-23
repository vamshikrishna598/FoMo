"""Independent debt, cash-flow and limits validation for convertible bonds."""

from __future__ import annotations

from math import exp
from time import perf_counter
from typing import Any

from derivpricing.instruments.equity.convertible_bond import ConvertibleBond

from .schema import BenchmarkStrength, TestCategory, ValidationResult

DEFAULT_BOND = ConvertibleBond(
    face=100.0,
    days=365,
    coupon_rate=0.04,
    conversion_ratio=1.0,
)


def _result(
    name: str,
    production: float,
    reference: float,
    tolerance: float,
    *,
    methodology: str,
    category: TestCategory = TestCategory.PRICE,
    strength: BenchmarkStrength = BenchmarkStrength.INDEPENDENT_BENCHMARK,
    **kwargs: Any,
) -> ValidationResult:
    return ValidationResult.from_values(
        instrument="convertible_bond",
        model="independent continuous-coupon and contract-limit checks",
        pricing_engine="binomial CRR / deterministic debt cash flows",
        test_category=category,
        benchmark_strength=strength,
        reference_methodology=f"{name}: {methodology}",
        production_result=float(production),
        reference_result=float(reference),
        absolute_tolerance=tolerance,
        **kwargs,
    )


def independent_straight_bond(
    bond: ConvertibleBond, rate: float, spread: float = 0.0
) -> float:
    """Discount explicit deterministic debt cash flows without contract options."""
    coupons = dict(bond._coupons())
    yield_rate = rate + spread
    return sum(
        amount * exp(-yield_rate * day / 365.0)
        for day, amount in coupons.items()
    ) + bond.face * exp(-yield_rate * bond.days / 365.0)


def independent_bond_floor(
    bond: ConvertibleBond, rate: float, spread: float = 0.0
) -> float:
    """Backward induction of coupons, calls and puts at contract dates."""
    coupons = dict(bond._coupons())
    calls = dict(bond.calls)
    puts = dict(bond.puts)
    yield_rate = rate + spread
    events = sorted(set(coupons) | set(calls) | set(puts), reverse=True)
    value = bond.face
    last_day = bond.days
    for day in events:
        value *= exp(-yield_rate * (last_day - day) / 365.0)
        if day in calls:
            value = min(value, calls[day])
        if day in puts:
            value = max(value, puts[day])
        value += coupons.get(day, 0.0)
        last_day = day
    return value * exp(-yield_rate * last_day / 365.0)


def _quantlib_price(
    spot: float,
    rate: float,
    vol: float,
    spread: float,
    q: float,
    steps: int,
) -> float | None:
    try:
        import QuantLib as ql
    except ImportError:
        return None

    day_count = ql.Actual365Fixed()
    calendar = ql.NullCalendar()
    issue = ql.Date(1, 1, 2025)
    prior_evaluation_date = ql.Settings.instance().evaluationDate
    ql.Settings.instance().evaluationDate = issue
    maturity = issue + DEFAULT_BOND.days
    schedule = ql.Schedule(
        issue,
        maturity,
        ql.Period(12 // DEFAULT_BOND.frequency, ql.Months),
        calendar,
        ql.Unadjusted,
        ql.Unadjusted,
        ql.DateGeneration.Forward,
        False,
    )
    exercise = ql.AmericanExercise(issue, maturity)
    bond = ql.ConvertibleFixedCouponBond(
        exercise,
        DEFAULT_BOND.conversion_ratio,
        ql.CallabilitySchedule(),
        issue,
        0,
        [DEFAULT_BOND.coupon_rate],
        day_count,
        schedule,
        DEFAULT_BOND.face,
    )
    process = ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(spot)),
        ql.YieldTermStructureHandle(
            ql.FlatForward(issue, q, day_count)
        ),
        ql.YieldTermStructureHandle(
            ql.FlatForward(issue, rate, day_count)
        ),
        ql.BlackVolTermStructureHandle(
            ql.BlackConstantVol(issue, calendar, vol, day_count)
        ),
    )
    try:
        bond.setPricingEngine(
            ql.BinomialCRRConvertibleEngine(
                process, steps, ql.QuoteHandle(ql.SimpleQuote(spread))
            )
        )
        return float(bond.NPV())
    finally:
        ql.Settings.instance().evaluationDate = prior_evaluation_date


def validate_convertible_debt(
    bond: ConvertibleBond = DEFAULT_BOND,
    rate: float = 0.03,
    spread: float = 0.02,
) -> list[ValidationResult]:
    started = perf_counter()
    production_straight = bond.straight_bond(rate, spread)
    reference_straight = independent_straight_bond(bond, rate, spread)
    production_floor = bond.bond_floor(rate, spread)
    reference_floor = independent_bond_floor(bond, rate, spread)
    elapsed = (perf_counter() - started) * 1000.0
    inputs = {
        "face": bond.face,
        "days": bond.days,
        "coupon_rate": bond.coupon_rate,
        "conversion_ratio": bond.conversion_ratio,
        "rate": rate,
        "spread": spread,
    }
    return [
        _result(
            "straight_bond",
            production_straight,
            reference_straight,
            1e-10,
            methodology="ACT/365 discounting of principal and coupons",
            runtime_ms=elapsed,
            input_parameters=inputs,
        ),
        _result(
            "bond_floor",
            production_floor,
            reference_floor,
            1e-10,
            methodology="independent backward option-date induction",
            runtime_ms=elapsed,
            input_parameters=inputs,
            category=TestCategory.BOUNDS,
        ),
    ]


def validate_convertible_limits(
    bond: ConvertibleBond = DEFAULT_BOND,
    *,
    spot: float = 100.0,
    rate: float = 0.03,
    vol: float = 0.25,
    spread: float = 0.02,
    q: float = 0.01,
    steps: int = 256,
) -> list[ValidationResult]:
    started = perf_counter()
    result = bond.price_binomial(
        spot, rate, vol, spread, q, steps, return_result=True
    )
    debt_only = ConvertibleBond(
        bond.face,
        bond.days,
        bond.coupon_rate,
        0.0,
        bond.frequency,
        bond.calls,
        bond.puts,
        bond.conversion_start,
        bond.coupons,
    ).price_binomial(
        spot, rate, vol, spread, q, steps, return_result=True
    )
    deep_itm = bond.price_binomial(
        10 * bond.face / max(bond.conversion_ratio, 1e-12),
        rate,
        vol,
        spread,
        q,
        steps,
    )
    expected_itm_floor = (
        10 * bond.face
        if not bond.calls and not bond.puts
        else None
    )
    rows = [
        _result(
            "component_sum",
            result.price,
            result.cash_component + result.equity_component,
            1e-10,
            methodology="TF decomposition must exactly sum to value",
            strength=BenchmarkStrength.FINANCIAL_IDENTITY,
            runtime_ms=(perf_counter() - started) * 1000.0,
            input_parameters={"steps": steps},
        ),
        _result(
            "zero_conversion_ratio",
            debt_only.price,
            result.bond_floor,
            1e-10,
            methodology="zero-ratio CRR limit equals callable debt floor",
            category=TestCategory.BOUNDS,
            runtime_ms=(perf_counter() - started) * 1000.0,
            input_parameters={"steps": steps},
        ),
    ]
    if expected_itm_floor is not None:
        rows.append(
            ValidationResult.from_values(
                instrument="convertible_bond",
                model="binomial convertible",
                pricing_engine="binomial CRR",
                test_category=TestCategory.BOUNDS,
                benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                reference_methodology="deep-ITM value is bounded below by conversion value",
                production_result=deep_itm,
                reference_result=expected_itm_floor,
                absolute_tolerance=0.0,
                status="PASS" if deep_itm >= expected_itm_floor - 1e-8 else "FAIL",
                explanation="Conversion lower bound; not an equality check.",
                input_parameters={"steps": steps},
            )
        )
    return rows


def validate_convertible_greeks(
    bond: ConvertibleBond = DEFAULT_BOND,
    *,
    spot: float = 100.0,
    rate: float = 0.03,
    vol: float = 0.25,
    spread: float = 0.02,
    q: float = 0.01,
    steps: int = 256,
    bump: float = 0.02,
) -> list[ValidationResult]:
    started = perf_counter()
    actual = bond.greeks(spot, rate, vol, spread, q, steps, bump)
    h = spot * bump
    expected_delta = (
        bond.price(spot + h, rate, vol, spread, q, steps)
        - bond.price(spot - h, rate, vol, spread, q, steps)
    ) / (2 * h)
    expected_cs01 = (
        bond.price(spot, rate, vol, spread + 0.0001, q, steps)
        - (
            bond.price(spot, rate, vol, spread - 0.0001, q, steps)
            if spread >= 0.0001
            else bond.price(spot, rate, vol, spread, q, steps)
        )
    ) / (2 if spread >= 0.0001 else 1)
    elapsed = (perf_counter() - started) * 1000.0
    return [
        _result(
            "delta",
            actual["delta"],
            expected_delta,
            1e-12,
            methodology="independent finite difference from bumped prices",
            category=TestCategory.GREEKS,
            runtime_ms=elapsed,
            input_parameters={"spot_bump": bump, "steps": steps},
        ),
        _result(
            "cs01",
            actual["cs01"],
            expected_cs01,
            1e-12,
            methodology="one-basis-point parallel credit finite difference",
            category=TestCategory.GREEKS,
            runtime_ms=elapsed,
            input_parameters={"spread_bump": 0.0001, "steps": steps},
        ),
    ]


def validate_convertible_quantlib(
    *,
    spot: float = 100.0,
    rate: float = 0.03,
    vol: float = 0.25,
    spread: float = 0.02,
    q: float = 0.01,
    steps: int = 256,
) -> ValidationResult:
    started = perf_counter()
    production = DEFAULT_BOND.price(spot, rate, vol, spread, q, steps)
    reference = _quantlib_price(spot, rate, vol, spread, q, steps)
    if reference is None:
        return ValidationResult.from_values(
            instrument="convertible_bond",
            model="CRR convertible",
            pricing_engine="binomial CRR",
            test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="QuantLib BinomialCRRConvertibleEngine",
            production_result=production,
            reference_result=None,
            absolute_tolerance=0.0,
            status="UNAVAILABLE",
            explanation="QuantLib is not installed.",
        )
    return _result(
        "quantlib_price",
        production,
        reference,
        max(1.0, 0.01 * reference),
        methodology=(
            "QuantLib BinomialCRRConvertibleEngine; 1% tolerance permits "
            "documented exercise and TF convention differences"
        ),
        runtime_ms=(perf_counter() - started) * 1000.0,
        input_parameters={"steps": steps},
    )


def run_validations() -> list[ValidationResult]:
    """Run deterministic default fixture validation at the fast level.

    The fast level covers analytic debt cash flows, callable bond floor,
    conversion limits, component identity and Greeks, plus QuantLib when the
    optional dependency is available. Extended/custom levels are supported by
    calling the individual validators with alternate market or grid inputs.
    """
    return [
        *validate_convertible_debt(),
        *validate_convertible_limits(),
        *validate_convertible_greeks(),
        validate_convertible_quantlib(),
    ]
