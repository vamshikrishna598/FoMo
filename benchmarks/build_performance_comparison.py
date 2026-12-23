"""Build the minimal required original-versus-optimized performance report."""

from __future__ import annotations

import csv
import json
import statistics
import tracemalloc
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

import numpy as np
from profile_fomo_baseline import _invert_iv, _invert_iv_batch, _iv_fixture
from profile_phase5_remaining import (
    _portfolio_fixture,
    _reference_positions,
)

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "benchmarks" / "local_comparison.csv"


def _timed(call: Callable[[], Any], repetitions: int = 7) -> tuple[float, Any]:
    samples = []
    result = None
    for _ in range(repetitions):
        started = perf_counter()
        result = call()
        samples.append((perf_counter() - started) * 1000.0)
    return statistics.median(samples), result


def _peak(call: Callable[[], Any]) -> int:
    tracemalloc.start()
    tracemalloc.reset_peak()
    call()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return int(peak)


def _row(
    operation: str,
    size: str,
    original: tuple[float, Any],
    optimized: tuple[float, Any],
    *,
    memory_before: int,
    memory_after: int,
    error: float,
) -> dict[str, Any]:
    speedup = original[0] / optimized[0]
    return {
        "operation": operation,
        "input_size": size,
        "implementation": "vectorized/batched",
        "original_ms": original[0],
        "optimized_ms": optimized[0],
        "speedup": speedup,
        "memory_before": memory_before,
        "memory_after": memory_after,
        "numerical_error": error,
        "validation_status": (
            "PASS" if error <= 1e-10 and speedup > 1.0 else "REVIEW"
        ),
    }


def main() -> None:
    rows = []
    for count in (500, 1000):
        fixture = _iv_fixture(count)
        original = _timed(lambda: _invert_iv(fixture))
        optimized = _timed(lambda: _invert_iv_batch(fixture))
        error = float(
            np.max(
                np.abs(
                    np.asarray(original[1], dtype=float)
                    - np.asarray(optimized[1], dtype=float)
                )
            )
        )
        rows.append(
            _row(
                "iv_inversion",
                f"{count} quotes",
                original,
                optimized,
                memory_before=_peak(lambda: _invert_iv(fixture)),
                memory_after=_peak(lambda: _invert_iv_batch(fixture)),
                error=error,
            )
        )

    source = _portfolio_fixture(500)

    def original_position():
        return sum(
            source["engine"].value_position(position)
            for position in _reference_positions(source["portfolio"])
        )

    def optimized_position():
        return source["engine"].value(source["portfolio"])

    original = _timed(original_position)
    optimized = _timed(optimized_position)
    rows.append(
        _row(
            "portfolio_grouping",
            "500 repeated trades",
            original,
            optimized,
            memory_before=_peak(original_position),
            memory_after=_peak(optimized_position),
            error=abs(float(original[1]) - float(optimized[1])),
        )
    )

    remaining = json.loads(
        (ROOT / "benchmarks" / "local_remaining.json").read_text(encoding="utf-8")
    )
    for item in remaining:
        if item["operation"] == "portfolio_scenario_500_scalar_copy_grouping":
            rows.append(
                {
                    "operation": "portfolio_scenario",
                    "input_size": "500 trades; 4 factors",
                    "implementation": "scalar fast path + grouped positions",
                    "original_ms": item["original_ms"],
                    "optimized_ms": item["optimized_ms"],
                    "speedup": item["speedup"],
                    "memory_before": "",
                    "memory_after": "",
                    "numerical_error": 0.0,
                    "validation_status": (
                        "PASS" if item["exact_output"] else "FAIL"
                    ),
                }
            )
    with TARGET.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print(TARGET)


if __name__ == "__main__":
    main()
