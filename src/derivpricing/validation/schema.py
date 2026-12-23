"""Common, JSON-safe schema for independent validation outcomes."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from math import isfinite
from time import perf_counter
from typing import Any, Mapping
from uuid import uuid4


class ValidationStatus(str, Enum):
    PASS = "PASS"
    REVIEW = "REVIEW"
    FAIL = "FAIL"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class BenchmarkStrength(str, Enum):
    INDEPENDENT_BENCHMARK = "independent_benchmark"
    CROSS_ENGINE = "cross_engine_consistency"
    FINANCIAL_IDENTITY = "financial_identity"
    CALIBRATION_FIT = "calibration_fit"
    STATISTICAL = "statistical_validation"
    REGRESSION = "regression_test"


class TestCategory(str, Enum):
    PRICE = "price"
    BOUNDS = "bounds"
    PARITY = "parity"
    GREEKS = "greeks"
    CONVERGENCE = "convergence"
    STATISTICAL = "statistical"
    CALIBRATION = "calibration"
    LIFECYCLE = "lifecycle"
    MARKET_CONSISTENCY = "market_consistency"
    PERFORMANCE = "performance"


@dataclass(frozen=True)
class ValidationResult:
    validation_id: str
    instrument: str
    model: str
    pricing_engine: str
    test_category: str
    benchmark_strength: str
    reference_methodology: str
    production_result: Any
    reference_result: Any
    absolute_tolerance: float
    relative_tolerance: float | None
    status: str
    explanation: str
    market_snapshot_id: str | None = None
    input_parameters: Mapping[str, Any] = field(default_factory=dict)
    absolute_error: float | None = None
    relative_error: float | None = None
    standard_error: float | None = None
    confidence_interval: tuple[float, float] | None = None
    z_score: float | None = None
    runtime_ms: float | None = None
    random_seed: int | None = None
    numerical_resolution: Mapping[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    implementation_version: str = "phase2"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_values(
        cls,
        *,
        instrument: str,
        model: str,
        pricing_engine: str,
        test_category: TestCategory | str,
        benchmark_strength: BenchmarkStrength | str,
        reference_methodology: str,
        production_result: Any,
        reference_result: Any,
        absolute_tolerance: float,
        relative_tolerance: float | None = None,
        standard_error: float | None = None,
        confidence_interval: tuple[float, float] | None = None,
        runtime_ms: float | None = None,
        explanation: str = "",
        status: ValidationStatus | str | None = None,
        **kwargs: Any,
    ) -> "ValidationResult":
        absolute = float(absolute_tolerance)
        if not isfinite(absolute) or absolute < 0:
            raise ValueError("absolute_tolerance must be finite and nonnegative")
        if relative_tolerance is not None and (
            not isfinite(float(relative_tolerance))
            or float(relative_tolerance) < 0
        ):
            raise ValueError("relative_tolerance must be finite and nonnegative")
        absolute_error = relative_error = None
        if production_result is not None and reference_result is not None:
            try:
                absolute_error = abs(
                    float(production_result) - float(reference_result)
                )
                denominator = abs(float(reference_result))
                relative_error = (
                    absolute_error / denominator if denominator > 0 else None
                )
            except (TypeError, ValueError):
                pass
        if status is None:
            if absolute_error is None:
                status_value = ValidationStatus.UNAVAILABLE.value
            else:
                relative_ok = (
                    relative_error is not None
                    and relative_tolerance is not None
                    and relative_error <= float(relative_tolerance)
                )
                status_value = (
                    ValidationStatus.PASS.value
                    if absolute_error <= absolute
                    or relative_ok
                    else ValidationStatus.FAIL.value
                )
        else:
            status_value = str(getattr(status, "value", status)).upper()
            if status_value not in {item.value for item in ValidationStatus}:
                raise ValueError(f"Unsupported validation status: {status}")
        z_score = kwargs.pop("z_score", None)
        if (
            absolute_error is not None
            and standard_error is not None
            and float(standard_error) > 0
        ):
            signed = float(production_result) - float(reference_result)
            z_score = signed / float(standard_error)
        return cls(
            validation_id=uuid4().hex,
            instrument=str(instrument),
            model=str(model),
            pricing_engine=str(pricing_engine),
            test_category=str(
                getattr(test_category, "value", test_category)
            ),
            benchmark_strength=str(
                getattr(benchmark_strength, "value", benchmark_strength)
            ),
            reference_methodology=str(reference_methodology),
            production_result=production_result,
            reference_result=reference_result,
            absolute_tolerance=absolute,
            relative_tolerance=relative_tolerance,
            status=status_value,
            explanation=explanation,
            absolute_error=absolute_error,
            relative_error=relative_error,
            standard_error=standard_error,
            confidence_interval=confidence_interval,
            z_score=z_score,
            runtime_ms=runtime_ms,
            **kwargs,
        )

    def to_dict(self) -> dict[str, Any]:
        return _json_safe(asdict(self))


class timed_validation:
    """Measure one validation closure without contaminating benchmark math."""

    def __enter__(self) -> "timed_validation":
        self.started = perf_counter()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.elapsed_ms = (perf_counter() - self.started) * 1000.0


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            return None
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "item"):
        return _json_safe(value.item())
    if hasattr(value, "tolist"):
        return _json_safe(value.tolist())
    return str(value)
