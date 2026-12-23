"""Phase 2 validation for European equity options."""

from __future__ import annotations

from math import exp

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.instruments.equity.EuropeanOption import EuropeanOption

from .option_references import european_bsm, european_iv, quantlib_european
from .schema import BenchmarkStrength, TestCategory, ValidationResult, ValidationStatus

DEFAULT = dict(
    spot=100.0,
    strike=100.0,
    days=365,
    volatility=0.25,
    rate=0.03,
    dividend_yield=0.01,
)
CRR_STEPS = (25, 50, 100, 200, 400, 800, 1000, 2000, 4000)


def _case_result(
    *,
    pricing_engine: str,
    category: TestCategory,
    strength: BenchmarkStrength,
    methodology: str,
    actual,
    reference,
    tolerance: float,
    explanation: str = "",
    **kwargs,
) -> ValidationResult:
    return ValidationResult.from_values(
        instrument="european_option",
        model="Black-Scholes-Merton",
        pricing_engine=pricing_engine,
        test_category=category,
        benchmark_strength=strength,
        reference_methodology=methodology,
        production_result=actual,
        reference_result=reference,
        absolute_tolerance=tolerance,
        explanation=explanation,
        input_parameters=DEFAULT.copy(),
        **kwargs,
    )


def validate_bsm_reference() -> list[ValidationResult]:
    """Validate calls and puts against an independent closed form."""
    rows = []
    for option_type in ("call", "put"):
        option = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], option_type)
        reference = european_bsm(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        actual = option.price_bsm(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _case_result(
                pricing_engine="analytic_bsm",
                category=TestCategory.PRICE,
                strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                methodology="Independent NormalDist Black-Scholes formula",
                actual=actual,
                reference=reference,
                tolerance=2e-10,
            )
        )
    return rows


def validate_zero_volatility_and_bounds() -> list[ValidationResult]:
    """Validate deterministic limits and standard no-arbitrage bounds."""
    rows = []
    for option_type in ("call", "put"):
        option = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], option_type)
        reference = european_bsm(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            0.0,
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        actual = option.price_bsm(
            DEFAULT["spot"], DEFAULT["rate"], 0.0, DEFAULT["dividend_yield"]
        )
        rows.append(
            _case_result(
                pricing_engine="analytic_bsm_zero_vol",
                category=TestCategory.BOUNDS,
                strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                methodology="Discounted payoff of the deterministic forward",
                actual=actual,
                reference=reference,
                tolerance=2e-10,
                metadata={"audit_findings": ["A-012"]},
            )
        )
    time = DEFAULT["days"] / 365.0
    spot_pv = DEFAULT["spot"] * exp(-DEFAULT["dividend_yield"] * time)
    strike_pv = DEFAULT["strike"] * exp(-DEFAULT["rate"] * time)
    for option_type, lower, upper in (
        ("call", max(spot_pv - strike_pv, 0.0), spot_pv),
        ("put", max(strike_pv - spot_pv, 0.0), strike_pv),
    ):
        actual = EuropeanOption(
            DEFAULT["strike"], DEFAULT["days"], option_type
        ).price_bsm(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["dividend_yield"],
        )
        inside = lower - 1e-12 <= actual <= upper + 1e-12
        rows.append(
            ValidationResult.from_values(
                instrument="european_option",
                model="Black-Scholes-Merton",
                pricing_engine="analytic_bsm",
                test_category=TestCategory.BOUNDS,
                benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                reference_methodology="No-arbitrage intrinsic and asset bounds",
                production_result=actual,
                reference_result=(lower, upper),
                absolute_tolerance=0.0,
                status=ValidationStatus.PASS if inside else ValidationStatus.FAIL,
                explanation=f"{option_type} lies in [{lower}, {upper}]",
                input_parameters=DEFAULT.copy(),
                metadata={"bounds": {"lower": lower, "upper": upper}},
            )
        )
    return rows


def validate_put_call_parity() -> ValidationResult:
    call = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], "call").price_bsm(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["dividend_yield"],
    )
    put = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], "put").price_bsm(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["dividend_yield"],
    )
    time = DEFAULT["days"] / 365.0
    expected = (
        DEFAULT["spot"] * exp(-DEFAULT["dividend_yield"] * time)
        - DEFAULT["strike"] * exp(-DEFAULT["rate"] * time)
    )
    return _case_result(
        pricing_engine="analytic_bsm",
        category=TestCategory.PARITY,
        strength=BenchmarkStrength.FINANCIAL_IDENTITY,
        methodology="C-P = S exp(-qT) - K exp(-rT)",
        actual=call - put,
        reference=expected,
        tolerance=2e-10,
    )


def validate_implied_volatility() -> list[ValidationResult]:
    """IV round trip with residual, directly addressing A-029."""
    rows = []
    for option_type in ("call", "put"):
        target_vol = DEFAULT["volatility"]
        target_price = european_bsm(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            target_vol,
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        inverted = volEngine.implied_volatility(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["days"] / 365.0,
            option_type,
            target_price,
            rate=DEFAULT["rate"],
            dividend_yield=DEFAULT["dividend_yield"],
        )
        independent = european_iv(
            target_price,
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _case_result(
                pricing_engine="implied_volatility",
                category=TestCategory.CALIBRATION,
                strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                methodology="Independent bisection-only Black-Scholes inversion",
                actual=inverted,
                reference=independent,
                tolerance=2e-8,
                metadata={"audit_findings": ["A-029"]},
            )
        )
        if inverted is not None:
            residual = european_bsm(
                DEFAULT["spot"],
                DEFAULT["strike"],
                DEFAULT["rate"],
                inverted,
                DEFAULT["days"],
                option_type,
                DEFAULT["dividend_yield"],
            ) - target_price
            rows.append(
                _case_result(
                    pricing_engine="implied_volatility_price_residual",
                    category=TestCategory.CALIBRATION,
                    strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                    methodology="Independent BSM repricing residual",
                    actual=residual,
                    reference=0.0,
                    tolerance=2e-9,
                    metadata={"audit_findings": ["A-029"], "option_type": option_type},
                )
            )
    return rows


def validate_crr_convergence() -> list[ValidationResult]:
    """Expose raw CRR values and apply an explicit first-order policy."""
    reference = european_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        DEFAULT["dividend_yield"],
    )
    rows = []
    errors = {}
    for steps in CRR_STEPS:
        actual = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], "call").price_binomial(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            steps,
            DEFAULT["dividend_yield"],
        )
        errors[steps] = abs(actual - reference)
        rows.append(
            _case_result(
                pricing_engine="crr_binomial",
                category=TestCategory.CONVERGENCE,
                strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                methodology="Independent analytic BSM reference",
                actual=actual,
                reference=reference,
                tolerance=2.55 / steps,
                numerical_resolution={"steps": steps},
                metadata={
                    "audit_findings": ["A-021"],
                    "raw_absolute_error": errors[steps],
                    "policy": "first-order_error_envelope_C_over_steps_C=2.55",
                },
            )
        )
    tail = tuple(errors[n] for n in (1000, 2000, 4000))
    policy_pass = tail[0] > tail[1] > tail[2] and tail[-1] <= 7.5e-4
    rows.append(
        _case_result(
            pricing_engine="crr_convergence_policy",
            category=TestCategory.CONVERGENCE,
            strength=BenchmarkStrength.CROSS_ENGINE,
            methodology="Raw CRR tail monotonicity and 4000-step absolute error ceiling",
            actual=tail[-1],
            reference=0.0,
            tolerance=7.5e-4,
            status=ValidationStatus.PASS if policy_pass else ValidationStatus.REVIEW,
            numerical_resolution={"steps": [1000, 2000, 4000]},
            metadata={
                "audit_findings": ["A-021"],
                "raw_errors": tail,
                "convergence_ratios": [
                    tail[0] / tail[1],
                    tail[1] / tail[2],
                ],
            },
        )
    )
    return rows


def validate_pde_convergence() -> list[ValidationResult]:
    reference = european_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        DEFAULT["dividend_yield"],
    )
    rows = []
    errors = []
    for space, time in ((200, 100), (400, 200), (800, 400), (1200, 600)):
        actual = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], "call").price_pde(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            space,
            time,
            DEFAULT["dividend_yield"],
        )
        error = abs(actual - reference)
        errors.append(error)
        rows.append(
            _case_result(
                pricing_engine="crank_nicolson_pde",
                category=TestCategory.CONVERGENCE,
                strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                methodology="Independent analytic BSM reference",
                actual=actual,
                reference=reference,
                tolerance=(
                    0.01 if space == 200 else
                    0.005 if space == 400 else
                    0.003
                ),
                numerical_resolution={"space_steps": space, "time_steps": time},
            )
        )
    rows.append(
        ValidationResult.from_values(
            instrument="european_option",
            model="Black-Scholes-Merton",
            pricing_engine="pde_convergence_policy",
            test_category=TestCategory.CONVERGENCE,
            benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
            reference_methodology="PDE absolute errors decrease to a 0.001 ceiling",
            production_result=errors[-1],
            reference_result=0.0,
            absolute_tolerance=0.001,
            status=(
                ValidationStatus.PASS
                if errors[-1] < errors[0] and errors[-1] <= 0.001
                else ValidationStatus.REVIEW
            ),
            input_parameters=DEFAULT.copy(),
            numerical_resolution={
                "space_steps": [200, 400, 800, 1200],
                "time_steps": [100, 200, 400, 600],
            },
            metadata={"raw_errors": errors},
        )
    )
    return rows


def validate_monte_carlo_statistics() -> list[ValidationResult]:
    """Compare MC estimates, confidence intervals, and variance reductions."""
    reference = european_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        DEFAULT["dividend_yield"],
    )
    rows = []
    results = {}
    for method in ("regular", "antithetic", "control"):
        sampled = EuropeanOption(
            DEFAULT["strike"], DEFAULT["days"], "call"
        ).price_mc(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            200_000,
            17,
            method,
            DEFAULT["dividend_yield"],
        )
        results[method] = sampled
        lower, upper = sampled.ci95
        contains = lower - 1e-12 <= reference <= upper + 1e-12
        rows.append(
            ValidationResult.from_values(
                instrument="european_option",
                model="Black-Scholes-Merton",
                pricing_engine=f"monte_carlo_{method}",
                test_category=TestCategory.STATISTICAL,
                benchmark_strength=BenchmarkStrength.STATISTICAL,
                reference_methodology="Independent analytic BSM and 95% normal CI",
                production_result=sampled.price,
                reference_result=reference,
                absolute_tolerance=max(4.0 * sampled.standard_error, 0.02),
                standard_error=sampled.standard_error,
                confidence_interval=(lower, upper),
                z_score=(sampled.price - reference) / sampled.standard_error,
                status=ValidationStatus.PASS if contains else ValidationStatus.REVIEW,
                random_seed=17,
                numerical_resolution={"paths": sampled.paths, "method": method},
                input_parameters=DEFAULT.copy(),
            )
        )
    for method in ("antithetic", "control"):
        ratio = results[method].standard_error / results["regular"].standard_error
        rows.append(
            ValidationResult.from_values(
                instrument="european_option",
                model="Black-Scholes-Merton",
                pricing_engine=f"monte_carlo_{method}",
                test_category=TestCategory.STATISTICAL,
                benchmark_strength=BenchmarkStrength.STATISTICAL,
                reference_methodology="SE reduction versus same-seed regular terminal sampling",
                production_result=ratio,
                reference_result=1.0,
                absolute_tolerance=0.95,
                status=ValidationStatus.PASS if ratio < 0.95 else ValidationStatus.REVIEW,
                random_seed=17,
                numerical_resolution={"paths": results[method].paths},
                metadata={"standard_error_ratio_to_regular": ratio},
                input_parameters=DEFAULT.copy(),
            )
        )
    return rows


def validate_quantlib_benchmark() -> ValidationResult:
    try:
        reference = quantlib_european(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["days"],
            "call",
            DEFAULT["dividend_yield"],
        )
    except (ImportError, ModuleNotFoundError):
        return ValidationResult.from_values(
            instrument="european_option",
            model="Black-Scholes-Merton",
            pricing_engine="analytic_bsm",
            test_category=TestCategory.PRICE,
            benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
            reference_methodology="QuantLib AnalyticEuropeanEngine",
            production_result=None,
            reference_result=None,
            absolute_tolerance=5e-7,
            status=ValidationStatus.UNAVAILABLE,
            explanation="QuantLib is not installed in this interpreter",
            input_parameters=DEFAULT.copy(),
        )
    actual = EuropeanOption(DEFAULT["strike"], DEFAULT["days"], "call").price_bsm(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["dividend_yield"],
    )
    return _case_result(
        pricing_engine="analytic_bsm",
        category=TestCategory.PRICE,
        strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        methodology="QuantLib AnalyticEuropeanEngine, Actual365Fixed",
        actual=actual,
        reference=reference,
        tolerance=5e-7,
    )


def validate_market_adapter_limitations() -> list[ValidationResult]:
    """Verify A-012/A-013 supported deterministic and carry limits."""
    from types import SimpleNamespace

    from derivpricing.instruments.equity.market_adapter import single_market_inputs

    market = SimpleNamespace(
        spot=DEFAULT["spot"],
        data_sources={},
        resolved_market_inputs={},
        get_rate=lambda _days: DEFAULT["rate"],
        get_dividend_yield=lambda _days: DEFAULT["dividend_yield"],
    )
    rows = []
    for value, finding, label in ((0.0, "A-012", "zero_vol"), (-0.01, "A-013", "negative_q")):
        try:
            kwargs = (
                {"vol": value, "dividend_yield": DEFAULT["dividend_yield"]}
                if finding == "A-012"
                else {"vol": DEFAULT["volatility"], "dividend_yield": value}
            )
            single_market_inputs(market, DEFAULT["days"], **kwargs)
        except ValueError:
            accepted = False
        else:
            accepted = True
        expected = True
        rows.append(
            ValidationResult.from_values(
                instrument="european_option_market_adapter",
                model="input-validation",
                pricing_engine="single_market_inputs",
                test_category=TestCategory.MARKET_CONSISTENCY,
                benchmark_strength=BenchmarkStrength.REGRESSION,
                reference_methodology="Centralized adapter accepts mathematically valid override",
                production_result=float(accepted),
                reference_result=float(expected),
                absolute_tolerance=0.0,
                status=ValidationStatus.PASS if accepted else ValidationStatus.FAIL,
                explanation=(
                    "The centralized adapter preserves the deterministic zero-vol limit."
                    if finding == "A-012"
                    else "Signed carry is finite and accepted by supported flat-GBM pricers."
                ),
                metadata={"audit_findings": [finding], "case": label},
                input_parameters={**DEFAULT, "override": value},
            )
        )
    return rows


def validate_european_options() -> list[ValidationResult]:
    """Run the deterministic and statistical Phase 2 fixture level.

    The suite uses the shared ``FAST_CASES`` scale of local deterministic
    fixtures, plus fixed-seed MC and optional QuantLib checks. It does not use
    live market data or UI routes.
    """
    rows: list[ValidationResult] = []
    for validator in (
        validate_bsm_reference,
        validate_zero_volatility_and_bounds,
        validate_put_call_parity,
        validate_implied_volatility,
        validate_crr_convergence,
        validate_pde_convergence,
        validate_monte_carlo_statistics,
        validate_quantlib_benchmark,
        validate_market_adapter_limitations,
    ):
        result = validator()
        if isinstance(result, ValidationResult):
            rows.append(result)
        else:
            rows.extend(result)
    return rows


validate_european = validate_european_options


def run_validations():
    """No-argument entry point for central validation registration."""
    return validate_european_options()
