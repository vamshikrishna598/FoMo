"""Phase 2 validation for American equity options."""

from __future__ import annotations

from derivpricing.instruments.equity.AmericanOption import AmericanOption

from .option_references import deterministic_american, european_bsm, quantlib_american
from .schema import BenchmarkStrength, TestCategory, ValidationResult, ValidationStatus

DEFAULT = dict(
    spot=100.0,
    strike=100.0,
    days=365,
    volatility=0.25,
    rate=0.03,
    dividend_yield=0.01,
)


def _result(**kwargs) -> ValidationResult:
    common = dict(
        instrument="american_option",
        model="Black-Scholes-Merton with early exercise",
        test_category=TestCategory.PRICE,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        input_parameters=DEFAULT.copy(),
    )
    common.update(kwargs)
    return ValidationResult.from_values(**common)


def validate_early_exercise_identities() -> list[ValidationResult]:
    rows = []
    option = AmericanOption(DEFAULT["strike"], DEFAULT["days"], "put")
    american = option.price_binomial(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        2000,
        DEFAULT["dividend_yield"],
    )
    european = european_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "put",
        DEFAULT["dividend_yield"],
    )
    rows.append(
        _result(
            pricing_engine="crr_binomial",
            reference_methodology="American value is at least European and intrinsic",
            production_result=min(american - european, american - option.payoff(DEFAULT["spot"])),
            reference_result=0.0,
            absolute_tolerance=0.0,
            status=(
                ValidationStatus.PASS
                if american >= max(european, float(option.payoff(DEFAULT["spot"]))) - 1e-10
                else ValidationStatus.FAIL
            ),
            explanation="Minimum of early-exercise and intrinsic premia must be nonnegative",
            numerical_resolution={"steps": 2000},
            metadata={
                "european_value": european,
                "intrinsic_value": float(option.payoff(DEFAULT["spot"])),
            },
        )
    )
    no_div_call = AmericanOption(DEFAULT["strike"], DEFAULT["days"], "call").price_binomial(
        DEFAULT["spot"], DEFAULT["rate"], DEFAULT["volatility"], 2000, 0.0
    )
    no_div_european = european_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        0.0,
    )
    rows.append(
        _result(
            pricing_engine="crr_binomial",
            reference_methodology="No early exercise for nondividend-paying call with r >= 0",
            production_result=no_div_call,
            reference_result=no_div_european,
            absolute_tolerance=0.005,
            numerical_resolution={"steps": 2000},
        )
    )
    for option_type in ("call", "put"):
        deterministic = AmericanOption(
            DEFAULT["strike"], DEFAULT["days"], option_type
        ).price_binomial(
            DEFAULT["spot"], DEFAULT["rate"], 0.0, 200, DEFAULT["dividend_yield"]
        )
        reference = deterministic_american(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _result(
                pricing_engine="crr_zero_vol",
                reference_methodology="Independent discounted deterministic exercise search",
                production_result=deterministic,
                reference_result=reference,
                absolute_tolerance=1e-10,
                benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                explanation="Exact endpoints and analytic stationary point",
                numerical_resolution={"steps": 200},
                metadata={"option_type": option_type},
            )
        )
    return rows


def validate_early_exercise_premium() -> list[ValidationResult]:
    rows = []
    for steps in (1000, 2000, 4000):
        premium = AmericanOption(
            DEFAULT["strike"], DEFAULT["days"], "put"
        ).early_exercise_premium(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            steps,
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _result(
                pricing_engine="matched_crr",
                test_category=TestCategory.PARITY,
                benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                reference_methodology="Matched American and European CRR early-exercise premium",
                production_result=premium,
                reference_result=0.0,
                absolute_tolerance=0.0,
                status=ValidationStatus.PASS if premium >= -1e-10 else ValidationStatus.FAIL,
                numerical_resolution={"steps": steps},
            )
        )
    return rows


def validate_quantlib_benchmark() -> ValidationResult:
    try:
        reference = quantlib_american(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["days"],
            "put",
            DEFAULT["dividend_yield"],
            2000,
        )
    except (ImportError, ModuleNotFoundError):
        return _result(
            pricing_engine="crr_binomial",
            reference_methodology="QuantLib BinomialVanillaEngine CRR",
            production_result=None,
            reference_result=None,
            absolute_tolerance=0.005,
            status=ValidationStatus.UNAVAILABLE,
            explanation="QuantLib is not installed in this interpreter",
        )
    actual = AmericanOption(DEFAULT["strike"], DEFAULT["days"], "put").price_binomial(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        2000,
        DEFAULT["dividend_yield"],
    )
    return _result(
        pricing_engine="crr_binomial",
        reference_methodology="QuantLib 2000-step CRR BinomialVanillaEngine",
        production_result=actual,
        reference_result=reference,
        absolute_tolerance=0.001,
        numerical_resolution={"steps": 2000},
    )


def validate_pde_against_tree() -> list[ValidationResult]:
    rows = []
    option = AmericanOption(DEFAULT["strike"], DEFAULT["days"], "put")
    reference = option.price_binomial(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        4000,
        DEFAULT["dividend_yield"],
    )
    for space, time in ((300, 200), (600, 400), (900, 600)):
        actual = option.price_pde(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            space,
            time,
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _result(
                pricing_engine="red_black_psor_pde",
                test_category=TestCategory.CONVERGENCE,
                benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
                reference_methodology="Matched-parameter 4000-step American CRR",
                production_result=actual,
                reference_result=reference,
                absolute_tolerance=0.01,
                numerical_resolution={
                    "space_steps": space,
                    "time_steps": time,
                    "reference_steps": 4000,
                },
            )
        )
    return rows


def validate_american_options() -> list[ValidationResult]:
    """Run the Phase 2 American suite at FAST/extended numerical resolutions.

    It is market-data independent; QuantLib is optional, and no live fixture
    level is supported.
    """
    rows = []
    for validator in (
        validate_early_exercise_identities,
        validate_early_exercise_premium,
        validate_quantlib_benchmark,
        validate_pde_against_tree,
    ):
        result = validator()
        rows.append(result) if isinstance(result, ValidationResult) else rows.extend(result)
    return rows


validate_american = validate_american_options


def run_validations():
    """No-argument entry point for central validation registration."""
    return validate_american_options()
