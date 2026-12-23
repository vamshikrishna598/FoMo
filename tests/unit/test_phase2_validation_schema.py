import json

import pytest

from derivpricing.validation.reporting import as_csv, as_json, summary
from derivpricing.validation.runner import ValidationRunner
from derivpricing.validation.schema import (
    BenchmarkStrength,
    ValidationResult,
    ValidationStatus,
)
from derivpricing.validation.schema import TestCategory as Category


def example_result():
    return ValidationResult.from_values(
        instrument="european",
        model="BSM",
        pricing_engine="analytic",
        test_category=Category.PRICE,
        benchmark_strength=BenchmarkStrength.INDEPENDENT_BENCHMARK,
        reference_methodology="independent BSM",
        production_result=10.0,
        reference_result=10.000001,
        absolute_tolerance=2e-6,
        relative_tolerance=1e-7,
        input_parameters={"spot": 100, "strike": 100},
        numerical_resolution={"grid": "analytic"},
    )


def test_validation_result_is_json_safe_and_statuses_are_explicit():
    result = example_result()
    assert result.status == "PASS"
    assert result.absolute_error == pytest.approx(1e-6)
    assert json.loads(as_json([result]))[0]["validation_id"] == result.validation_id


def test_unavailable_result_never_becomes_pass():
    result = ValidationResult.from_values(
        instrument="heston",
        model="Heston",
        pricing_engine="quantlib",
        test_category="price",
        benchmark_strength="independent_benchmark",
        reference_methodology="QuantLib",
        production_result=1.0,
        reference_result=None,
        absolute_tolerance=1e-8,
    )
    assert result.status == ValidationStatus.UNAVAILABLE.value


def test_result_rejects_invalid_tolerance():
    with pytest.raises(ValueError, match="finite and nonnegative"):
        ValidationResult.from_values(
            instrument="european",
            model="BSM",
            pricing_engine="analytic",
            test_category="price",
            benchmark_strength="independent_benchmark",
            reference_methodology="test",
            production_result=1.0,
            reference_result=1.0,
            absolute_tolerance=float("nan"),
        )


def test_runner_and_reports_preserve_all_statuses():
    runner = ValidationRunner()
    runner.register("one", example_result)
    rows = runner.run()
    assert summary(rows) == {
        "total": 1,
        "counts": {"PASS": 1},
        "passed": 1,
        "failed": 0,
        "review": 0,
        "unavailable": 0,
        "not_applicable": 0,
    }
    assert b"validation_id" in as_csv(rows)
