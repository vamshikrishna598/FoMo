"""Phase 2 validation for cash- and asset-or-nothing options."""

from __future__ import annotations

from math import exp

from derivpricing.instruments.equity.digital import DigitalOption

from .option_references import digital_bsm, european_bsm, quantlib_digital
from .schema import BenchmarkStrength, TestCategory, ValidationResult, ValidationStatus

DEFAULT = dict(
    spot=100.0,
    strike=100.0,
    days=90,
    volatility=0.25,
    rate=0.03,
    dividend_yield=0.01,
    payout=2.5,
)


def _result(**kwargs) -> ValidationResult:
    common = dict(
        instrument="digital_option",
        model="Black-Scholes-Merton",
        pricing_engine="analytic_digital",
        input_parameters=DEFAULT.copy(),
    )
    common.update(kwargs)
    return ValidationResult.from_values(**common)


def validate_bsm_references() -> list[ValidationResult]:
    rows = []
    for payout_type in ("cash", "asset"):
        for option_type in ("call", "put"):
            actual = DigitalOption(
                DEFAULT["strike"],
                DEFAULT["days"],
                option_type,
                payout_type,
                DEFAULT["payout"],
            ).price_bsm(
                DEFAULT["spot"],
                DEFAULT["rate"],
                DEFAULT["volatility"],
                DEFAULT["dividend_yield"],
            )
            reference = digital_bsm(
                DEFAULT["spot"],
                DEFAULT["strike"],
                DEFAULT["rate"],
                DEFAULT["volatility"],
                DEFAULT["days"],
                option_type,
                payout_type,
                DEFAULT["payout"],
                DEFAULT["dividend_yield"],
            )
            rows.append(
                _result(
                    test_category=TestCategory.PRICE,
                    benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                    reference_methodology="Independent NormalDist digital BSM formula",
                    production_result=actual,
                    reference_result=reference,
                    absolute_tolerance=2e-10,
                    metadata={"payout_type": payout_type, "option_type": option_type},
                )
            )
    return rows


def validate_cash_and_asset_identities() -> list[ValidationResult]:
    rows = []
    time = DEFAULT["days"] / 365.0
    for payout_type, expected in (
        ("cash", DEFAULT["payout"] * exp(-DEFAULT["rate"] * time)),
        (
            "asset",
            DEFAULT["payout"]
            * DEFAULT["spot"]
            * exp(-DEFAULT["dividend_yield"] * time),
        ),
    ):
        values = [
            DigitalOption(
                DEFAULT["strike"],
                DEFAULT["days"],
                side,
                payout_type,
                DEFAULT["payout"],
            ).price_bsm(
                DEFAULT["spot"],
                DEFAULT["rate"],
                DEFAULT["volatility"],
                DEFAULT["dividend_yield"],
            )
            for side in ("call", "put")
        ]
        rows.append(
            _result(
                test_category=TestCategory.PARITY,
                benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                reference_methodology=(
                    "Complementary digital call plus put equals deterministic payout asset PV"
                ),
                production_result=sum(values),
                reference_result=expected,
                absolute_tolerance=2e-10,
                metadata={"payout_type": payout_type},
            )
        )
    for option_type in ("call", "put"):
        cash = DigitalOption(
            DEFAULT["strike"], DEFAULT["days"], option_type, "cash", 1.0
        ).price_bsm(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["dividend_yield"],
        )
        asset = DigitalOption(
            DEFAULT["strike"], DEFAULT["days"], option_type, "asset", 1.0
        ).price_bsm(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["dividend_yield"],
        )
        spread_vanilla = (
            asset - DEFAULT["strike"] * cash
            if option_type == "call"
            else DEFAULT["strike"] * cash - asset
        )
        reference = european_bsm(
            DEFAULT["spot"],
            DEFAULT["strike"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            DEFAULT["days"],
            option_type,
            DEFAULT["dividend_yield"],
        )
        rows.append(
            _result(
                test_category=TestCategory.PARITY,
                benchmark_strength=BenchmarkStrength.FINANCIAL_IDENTITY,
                reference_methodology="Asset/cash digital parity to independent vanilla BSM",
                production_result=spread_vanilla,
                reference_result=reference,
                absolute_tolerance=2e-10,
                metadata={"option_type": option_type},
            )
        )
    return rows


def validate_spread_convergence() -> list[ValidationResult]:
    rows = []
    errors = []
    widths = (1.0, 0.5, 0.25, 0.1, 0.05)
    option = DigitalOption(
        DEFAULT["strike"], DEFAULT["days"], "call", "cash", DEFAULT["payout"]
    )
    reference = digital_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        "cash",
        DEFAULT["payout"],
        DEFAULT["dividend_yield"],
    )
    for width in widths:
        actual = option.price_spread(
            DEFAULT["spot"],
            DEFAULT["rate"],
            DEFAULT["volatility"],
            width,
            DEFAULT["dividend_yield"],
        )
        errors.append(abs(actual - reference))
        rows.append(
            _result(
                pricing_engine="centered_vanilla_spread",
                test_category=TestCategory.CONVERGENCE,
                benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                reference_methodology="Independent cash-digital BSM reference",
                production_result=actual,
                reference_result=reference,
                absolute_tolerance=2e-3,
                numerical_resolution={"spread_width": width},
            )
        )
    rows.append(
        _result(
            pricing_engine="digital_spread_convergence_policy",
            test_category=TestCategory.CONVERGENCE,
            benchmark_strength=BenchmarkStrength.CROSS_ENGINE,
            reference_methodology="Monotone spread narrowing and 0.05-width error ceiling",
            production_result=errors[-1],
            reference_result=0.0,
            absolute_tolerance=0.0002,
            status=(
                ValidationStatus.PASS
                if errors[-1] == min(errors) and errors[-1] <= 0.0002
                else ValidationStatus.REVIEW
            ),
            numerical_resolution={"spread_widths": list(widths)},
            metadata={"raw_errors": errors},
        )
    )
    return rows


def validate_monte_carlo_statistics() -> list[ValidationResult]:
    rows = []
    option = DigitalOption(
        DEFAULT["strike"], DEFAULT["days"], "call", "cash", DEFAULT["payout"]
    )
    reference = digital_bsm(
        DEFAULT["spot"],
        DEFAULT["strike"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        DEFAULT["days"],
        "call",
        "cash",
        DEFAULT["payout"],
        DEFAULT["dividend_yield"],
    )
    sampled = option.price_mc(
        DEFAULT["spot"],
        DEFAULT["rate"],
        DEFAULT["volatility"],
        300_000,
        29,
        DEFAULT["dividend_yield"],
    )
    inside = sampled.ci95[0] <= reference <= sampled.ci95[1]
    rows.append(
        _result(
            pricing_engine="monte_carlo_exact_terminal",
            test_category=TestCategory.STATISTICAL,
            benchmark_strength=BenchmarkStrength.STATISTICAL,
            reference_methodology="Independent digital BSM and 95% normal CI",
            production_result=sampled.price,
            reference_result=reference,
            absolute_tolerance=4.0 * sampled.standard_error,
            standard_error=sampled.standard_error,
            confidence_interval=sampled.ci95,
            z_score=(sampled.price - reference) / sampled.standard_error,
            status=ValidationStatus.PASS if inside else ValidationStatus.REVIEW,
            random_seed=29,
            numerical_resolution={"paths": sampled.paths},
        )
    )
    return rows


def validate_zero_volatility() -> list[ValidationResult]:
    rows = []
    for payout_type in ("cash", "asset"):
        for option_type in ("call", "put"):
            option = DigitalOption(
                DEFAULT["strike"],
                DEFAULT["days"],
                option_type,
                payout_type,
                DEFAULT["payout"],
            )
            actual = option.price_bsm(
                DEFAULT["spot"], DEFAULT["rate"], 0.0, DEFAULT["dividend_yield"]
            )
            reference = digital_bsm(
                DEFAULT["spot"],
                DEFAULT["strike"],
                DEFAULT["rate"],
                0.0,
                DEFAULT["days"],
                option_type,
                payout_type,
                DEFAULT["payout"],
                DEFAULT["dividend_yield"],
            )
            rows.append(
                _result(
                    test_category=TestCategory.BOUNDS,
                    benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                    reference_methodology="Discounted strict-trigger deterministic payoff",
                    production_result=actual,
                    reference_result=reference,
                    absolute_tolerance=2e-10,
                    metadata={
                        "audit_findings": ["A-012"],
                        "payout_type": payout_type,
                        "option_type": option_type,
                    },
                )
            )
    return rows


def validate_quantlib_benchmark() -> list[ValidationResult]:
    rows = []
    for payout_type in ("cash", "asset"):
        for option_type in ("call", "put"):
            try:
                reference = quantlib_digital(
                    DEFAULT["spot"],
                    DEFAULT["strike"],
                    DEFAULT["rate"],
                    DEFAULT["volatility"],
                    DEFAULT["days"],
                    option_type,
                    payout_type,
                    DEFAULT["payout"],
                    DEFAULT["dividend_yield"],
                )
            except (ImportError, ModuleNotFoundError, AttributeError):
                rows.append(
                    _result(
                        test_category=TestCategory.PRICE,
                        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                        reference_methodology="QuantLib digital payoff engine",
                        production_result=None,
                        reference_result=None,
                        absolute_tolerance=2e-7,
                        status=ValidationStatus.UNAVAILABLE,
                        explanation=(
                            "QuantLib is unavailable or this build lacks "
                            "AnalyticDigitalEngine"
                        ),
                        metadata={"payout_type": payout_type, "option_type": option_type},
                    )
                )
                continue
            actual = DigitalOption(
                DEFAULT["strike"],
                DEFAULT["days"],
                option_type,
                payout_type,
                DEFAULT["payout"],
            ).price_bsm(
                DEFAULT["spot"],
                DEFAULT["rate"],
                DEFAULT["volatility"],
                DEFAULT["dividend_yield"],
            )
            import QuantLib as ql

            methodology = (
                "QuantLib AnalyticDigitalEngine, Actual365Fixed"
                if hasattr(ql, "AnalyticDigitalEngine")
                else (
                    "QuantLib AnalyticEuropeanEngine with "
                    "CashOrNothingPayoff/AssetOrNothingPayoff, Actual365Fixed"
                )
            )
            rows.append(
                _result(
                    test_category=TestCategory.PRICE,
                    benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
                    reference_methodology=methodology,
                    production_result=actual,
                    reference_result=reference,
                    absolute_tolerance=2e-7,
                    metadata={"payout_type": payout_type, "option_type": option_type},
                )
            )
    return rows


def validate_digital_options() -> list[ValidationResult]:
    """Run deterministic, spread, MC and optional QuantLib FAST fixtures.

    All cases are local and market-data independent; live-market fixtures are
    intentionally outside Phase 2 scope.
    """
    rows = []
    for validator in (
        validate_bsm_references,
        validate_zero_volatility,
        validate_cash_and_asset_identities,
        validate_spread_convergence,
        validate_monte_carlo_statistics,
        validate_quantlib_benchmark,
    ):
        rows.extend(validator())
    return rows


validate_digital = validate_digital_options


def run_validations():
    """No-argument entry point for central validation registration."""
    return validate_digital_options()
