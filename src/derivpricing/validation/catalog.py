"""Lazy discovery of independent validation suites."""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable
from inspect import signature

from .schema import ValidationResult

ALIASES = {
    "european": "european",
    "european_option": "european",
    "vanilla": "european",
    "american": "american",
    "american_option": "american",
    "digital": "digital",
    "digital_option": "digital",
    "asian": "asian",
    "asian_option": "asian",
    "barrier": "barrier",
    "barrier_option": "barrier",
    "lookback": "lookback",
    "lookback_option": "lookback",
    "basket": "basket",
    "basket_option": "basket",
    "variance": "variance_swap",
    "variance_swap": "variance_swap",
    "var_swap": "variance_swap",
    "autocall": "autocallable",
    "autocallable": "autocallable",
    "convertible": "convertible_bond",
    "convertible_bond": "convertible_bond",
}


def _instrument_key(value: str) -> str:
    key = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return ALIASES.get(key, key)


def discover() -> dict[str, str]:
    package = importlib.import_module(__package__)
    result: dict[str, str] = {}
    for module in pkgutil.walk_packages(
        package.__path__, prefix=f"{package.__name__}."
    ):
        if module.name.endswith(
            (
                "schema",
                "fixtures",
                "runner",
                "reporting",
                "catalog",
            )
        ):
            continue
        try:
            loaded = importlib.import_module(module.name)
        except Exception:
            continue
        if callable(getattr(loaded, "run_validations", None)):
            result[module.name.rsplit(".", 1)[-1]] = module.name
    return result


def run(
    scopes: Iterable[str] | None = None,
    *,
    instrument: str | None = None,
    fast_only: bool = False,
) -> list[ValidationResult]:
    suites = discover()
    selected = set(scopes or suites)
    unknown = selected.difference(suites)
    if unknown:
        raise KeyError(f"Unknown validation scopes: {sorted(unknown)}")
    rows: list[ValidationResult] = []
    for scope in sorted(selected):
        module = importlib.import_module(suites[scope])
        function = getattr(module, "run_validations")
        try:
            parameters = signature(function).parameters
            if "fast_only" in parameters or any(
                parameter.kind.name == "VAR_KEYWORD"
                for parameter in parameters.values()
            ):
                values = function(fast_only=fast_only)
            else:
                values = function()
        except Exception as exc:
            rows.append(
                ValidationResult.from_values(
                    instrument=scope,
                    model="suite",
                    pricing_engine="validation runner",
                    test_category="convergence",
                    benchmark_strength="independent_benchmark",
                    reference_methodology="validation suite execution",
                    production_result=None,
                    reference_result=None,
                    absolute_tolerance=0.0,
                    status="UNAVAILABLE",
                    explanation=(
                        f"{type(exc).__name__}: {exc}. Missing or broken "
                        "dependencies are not classified as successful."
                    ),
                )
            )
            continue
        values = (values,) if isinstance(values, ValidationResult) else values
        rows.extend(values)
    if instrument:
        normal = _instrument_key(instrument)
        rows = [
            row
            for row in rows
            if _instrument_key(row.instrument) == normal
        ]
    return rows
