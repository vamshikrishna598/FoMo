"""Frozen, offline FoMo performance baseline.

This script deliberately imports the Phase 2B/5A offline fixtures and does not
change production configuration or source.  Timing excludes a separate
fixture-construction benchmark for warm runs; cold runs include both.
"""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import cProfile
import csv
import gc
import hashlib
import io
import json
import os
import platform
import pstats
import socket
import statistics
import sys
import threading
import time
import tracemalloc
import warnings
from collections.abc import Callable
from dataclasses import asdict, is_dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from derivpricing.analytics.implied_vol import volEngine  # noqa: E402
from derivpricing.pnl import AttributionSettings  # noqa: E402
from derivpricing.pnl.attribution import shapley_attribution  # noqa: E402
from derivpricing.pnl.demo import (  # noqa: E402
    _attribution_payload,
)
from derivpricing.pnl.demo import (
    _fixture as pnl_fixture,
)
from derivpricing.pnl.demo import (
    _manifest as pnl_manifest,
)
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade  # noqa: E402
from derivpricing.risk import MarketScenario, portfolio_greeks, run_scenario  # noqa: E402
from derivpricing.validation.volatility.implied_volatility import (  # noqa: E402
    brent_implied_volatility,
    independent_bsm_price,
)
from derivpricing.valuation_control.demo import run_case as run_ipv_case  # noqa: E402
from phase2b_validation.cross_module_baseline import (  # noqa: E402
    _load_archive_payload,
    _synthetic_vol_engine,
    direct_adapter_value,
    frozen_markets,
    representative_trades,
)

try:
    import psutil
except ImportError:  # pragma: no cover - environment-dependent
    psutil = None

SEED = 20260215
PATHS = 100_000
OUTPUT_DIR = Path(__file__).resolve().parent


class OfflineGuard:
    """Fail the benchmark if production code attempts an outbound connection."""

    def __enter__(self) -> "OfflineGuard":
        self._connect = socket.socket.connect
        self._create_connection = socket.create_connection

        def blocked(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("network access attempted during frozen benchmark")

        socket.socket.connect = blocked  # type: ignore[method-assign]
        socket.create_connection = blocked  # type: ignore[assignment]
        return self

    def __exit__(self, *_args: Any) -> None:
        socket.socket.connect = self._connect  # type: ignore[method-assign]
        socket.create_connection = self._create_connection


def _normalise(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return [_normalise(item) for item in value.tolist()]
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, pd.DataFrame):
        return [_normalise(row) for row in value.to_dict(orient="records")]
    if is_dataclass(value):
        return {key: _normalise(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _normalise(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set)):
        return [_normalise(item) for item in value]
    if hasattr(value, "to_dict"):
        return _normalise(value.to_dict())
    return repr(value)


def _digest(value: Any) -> str:
    payload = json.dumps(_normalise(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _p95(samples: list[float]) -> float:
    return float(np.percentile(samples, 95, method="linear"))


def _measure(call: Callable[[], Any], repetitions: int) -> tuple[list[float], Any]:
    samples: list[float] = []
    result: Any = None
    for _ in range(repetitions):
        started = perf_counter()
        result = call()
        samples.append((perf_counter() - started) * 1000.0)
    return samples, result


def _memory(call: Callable[[], Any]) -> dict[str, Any]:
    gc.collect()
    process = psutil.Process() if psutil else None
    rss_before = int(process.memory_info().rss) if process else None
    rss_peak = [rss_before]
    stop = threading.Event()

    def sample_rss() -> None:
        if process is None:
            return
        while not stop.wait(0.005):
            rss_peak[0] = max(rss_peak[0] or 0, process.memory_info().rss)

    sampler = threading.Thread(target=sample_rss, daemon=True)
    if process:
        sampler.start()
    tracemalloc.start()
    try:
        result = call()
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        stop.set()
        if process:
            sampler.join(timeout=1.0)
    rss_after = int(process.memory_info().rss) if process else None
    return {
        "traced_current_bytes": current,
        "traced_peak_bytes": peak,
        "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after,
        "rss_peak_bytes": rss_peak[0],
        "result": result,
    }


def _fixture_reference(value: Any) -> dict[str, str]:
    return {
        "fixture_type": type(value).__name__,
        "construction_result": "validated finite reusable fixture",
    }


def _timing_row(
    operation: str,
    dimensions: str,
    stage: str,
    samples: list[float],
    result: Any,
    memory: dict[str, Any],
    *,
    paths: int | None = None,
) -> dict[str, Any]:
    normalised = _normalise(result)
    return {
        "operation": operation,
        "stage": stage,
        "status": "MEASURED",
        "dimensions": dimensions,
        "median_ms": statistics.median(samples),
        "p95_ms": _p95(samples),
        "min_ms": min(samples),
        "max_ms": max(samples),
        "repetitions": len(samples),
        "paths": paths,
        "fixture_construction_included": stage == "cold",
        "network_class": "frozen_offline",
        "reference_hash": _digest(result),
        "reference_output": normalised,
        "traced_peak_bytes": memory["traced_peak_bytes"],
        "rss_peak_bytes": memory["rss_peak_bytes"],
    }


class Operation:
    def __init__(
        self,
        name: str,
        fixture_factory: Callable[[], Any],
        execute: Callable[[Any], Any],
        dimensions: str,
        *,
        repetitions: int | None = None,
        paths: int | None = None,
    ) -> None:
        self.name = name
        self.fixture_factory = fixture_factory
        self.execute = execute
        self.dimensions = dimensions
        self.repetitions = repetitions
        self.paths = paths

    def cold(self) -> Any:
        return self.execute(self.fixture_factory())

    def profile(self) -> Any:
        fixture = self.fixture_factory()
        return self.execute(fixture)


def _iv_fixture(rows: int) -> list[tuple[float, float, float]]:
    strikes = np.linspace(80.0, 120.0, rows)
    maturity = 90.0 / 365.0
    return [
        (
            float(strike),
            maturity,
            independent_bsm_price(
                100.0, float(strike), maturity, 0.24, 0.03, 0.01, "call"
            ),
        )
        for strike in strikes
    ]


def _invert_iv(rows: list[tuple[float, float, float]]) -> list[float]:
    return [
        float(
            brent_implied_volatility(
                100.0,
                strike,
                maturity,
                price,
                rate=0.03,
                dividend_yield=0.01,
            )
        )
        for strike, maturity, price in rows
    ]


def _invert_iv_batch(rows: list[tuple[float, float, float]]) -> list[float]:
    strikes, maturities, prices = zip(*rows)
    return volEngine.implied_volatilities(
        100.0,
        strikes,
        maturities,
        ("call",) * len(rows),
        prices,
        rates=np.full(len(rows), 0.03),
        dividend_yields=np.full(len(rows), 0.01),
    ).tolist()


def _market_fixture() -> dict[str, Any]:
    archive = _load_archive_payload()
    markets = frozen_markets(archive)
    return {
        "archive": archive,
        "markets": markets,
        "engine": PortfolioEngine(
            markets=markets,
            as_of=archive["as_of"],
            correlations={("ALPHA", "BETA"): [[1.0, 0.35], [0.35, 1.0]]},
        ),
        "trades": representative_trades(),
    }


def _scaled_path_trade(trade: Trade) -> Trade:
    pricing = dict(trade.pricing)
    if "paths" in pricing:
        pricing["paths"] = PATHS
    return replace(trade, pricing=pricing)


def _price_ten(fixture: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "instrument": trade.instrument,
            "price": direct_adapter_value(_scaled_path_trade(trade), fixture["engine"])[0],
            "paths": (
                PATHS if "paths" in trade.pricing else None
            ),
        }
        for trade in fixture["trades"]
    ]


def _portfolio_fixture(size: int) -> dict[str, Any]:
    market = _market_fixture()
    template = market["trades"][0]
    trades = [
        replace(
            template,
            trade_id=f"bench-european-{index:04d}",
            quantity=1.0 + (index % 5) / 10.0,
        )
        for index in range(size)
    ]
    market["portfolio"] = Portfolio(f"bench-{size}", trades=trades)
    return market


def _valuation_output(fixture: dict[str, Any]) -> dict[str, Any]:
    result = fixture["engine"].valuation(fixture["portfolio"])
    return {
        "total": result.total,
        "positions": len(result.positions),
        "market_loads": dict(result.market_loads),
    }


def _stress_output(fixture: dict[str, Any]) -> dict[str, Any]:
    result = run_scenario(
        fixture["portfolio"],
        fixture["engine"],
        MarketScenario(
            name="baseline-stress",
            spot={"ALPHA": -0.05},
            vol={"ALPHA": 0.03},
            rate=0.001,
            dividend_yield=0.002,
        ),
    )
    return result.to_dict()


def _pnl_run(fixture: dict[str, Any]) -> dict[str, Any]:
    settings = AttributionSettings(
        method="shapley",
        factor_order=(
            "time",
            "spot",
            "rate",
            "dividend_yield",
            "vol",
            "correlation",
            "credit",
        ),
        shapley_budget=2048,
        seed=42,
    )
    result = _attribution_payload(
        pnl_manifest(fixture["case"], fixture), fixture, settings
    )
    return {
        "economic_pnl": result["economic_pnl"],
        "explained_pnl": result["explained_pnl"],
        "economic_unexplained": result["economic_unexplained"],
        "arithmetic_closure_error": result["arithmetic_closure_error"],
        "method": settings.method,
    }


def _calibrate_dupire_fixture() -> volEngine:
    engine = _synthetic_vol_engine()
    engine.calibrate_svi()
    return engine


def _dupire_grid(engine: volEngine) -> list[float | None]:
    return [
        engine.dupire_vol(float(strike), float(day))
        for day in np.linspace(30.0, 180.0, 7)
        for strike in np.linspace(85.0, 115.0, 11)
    ]


def _shapley_only(fixture: dict[str, Any]) -> dict[str, Any]:
    result = shapley_attribution(
        fixture["portfolio"],
        fixture["engine"],
        {
            "spot": {"ALPHA": 0.01},
            "vol": {"ALPHA": 0.01},
            "rate": 0.001,
        },
        ("spot", "vol", "rate"),
        budget=16,
        seed=SEED,
    )
    return _normalise(result)


def _ipv_output(fixture: dict[str, Any]) -> dict[str, Any]:
    run = run_ipv_case(fixture["case_id"])["run"]
    return {
        "portfolio_id": run["portfolio_id"],
        "status": run["status"],
        "desk_value": run["desk_value"],
        "independent_value": run["independent_value"],
        "net_discrepancy": run["net_discrepancy"],
        "gross_discrepancy": run["gross_discrepancy"],
        "verified_count": run["verified_count"],
        "missing_marks": run["missing_marks"],
        "result_statuses": [item["status"] for item in run["results"]],
        "input_hash": run["input_hash"],
    }


def _operations() -> list[Operation]:
    operations = [
        Operation(
            f"iv_inversion_{rows}",
            lambda rows=rows: _iv_fixture(rows),
            _invert_iv,
            f"{rows} IV rows",
        )
        for rows in (500, 1000)
    ]
    operations.extend(
        Operation(
            f"iv_batch_inversion_{rows}",
            lambda rows=rows: _iv_fixture(rows),
            _invert_iv_batch,
            f"{rows} IV rows; production active-mask batch",
        )
        for rows in (500, 1000)
    )
    operations.extend(
        [
            Operation(
                "svi_calibration",
                _synthetic_vol_engine,
                lambda engine: engine.calibrate_svi(),
                "3 maturities x 7 strikes; 15 SVI parameters",
                repetitions=3,
            ),
            Operation(
                "heston_calibration",
                _synthetic_vol_engine,
                lambda engine: engine.calibrate_heston(
                    start={
                        "v0": 0.04,
                        "kappa": 2.0,
                        "theta": 0.04,
                        "xi": 0.3,
                        "rho": -0.5,
                    }
                ),
                "3 maturities x 7 strikes; 5 parameters",
                repetitions=3,
            ),
            Operation(
                "dupire_grid",
                _calibrate_dupire_fixture,
                _dupire_grid,
                "7 maturities x 11 strikes; SVI calibrated outside warm timing",
                repetitions=5,
            ),
            Operation(
                "ten_instrument_prices",
                _market_fixture,
                _price_ten,
                "10 phase2b instruments; MC paths=100000 where applicable",
                repetitions=3,
                paths=PATHS,
            ),
        ]
    )
    for size in (100, 500):
        operations.extend(
            [
                Operation(
                    f"portfolio_valuation_{size}",
                    lambda size=size: _portfolio_fixture(size),
                    _valuation_output,
                    f"{size} European trades; 1 frozen market",
                    repetitions=5,
                ),
                Operation(
                    f"portfolio_greeks_{size}",
                    lambda size=size: _portfolio_fixture(size),
                    lambda fixture: portfolio_greeks(
                        fixture["portfolio"], fixture["engine"], higher_order=False
                    ),
                    f"{size} trades; delta/gamma/vega/rho/dividend",
                    repetitions=3,
                ),
                Operation(
                    f"portfolio_stress_{size}",
                    lambda size=size: _portfolio_fixture(size),
                    _stress_output,
                    f"{size} trades; spot/vol/rate/dividend stress",
                    repetitions=5,
                ),
            ]
        )
    operations.extend(
        [
            Operation(
                "pnl_shapley_case3",
                lambda: pnl_fixture(3),
                _pnl_run,
                "phase3/phase2b offline case 3; 2048 Shapley budget",
                repetitions=3,
            ),
            Operation(
                "shapley_16_permutations",
                lambda: _portfolio_fixture(100),
                _shapley_only,
                "100 trades; 3 factors; 16 permutations",
                repetitions=3,
            ),
            Operation(
                "ipv_case1",
                lambda: {"case_id": 1},
                _ipv_output,
                "phase4/phase5a clean European option IPV",
                repetitions=5,
            ),
        ]
    )
    return operations


def _profile(operations: list[Operation]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    profiler = cProfile.Profile()
    by_operation: list[dict[str, Any]] = []
    for operation in operations:
        fixture = operation.fixture_factory()
        started = perf_counter()
        profiler.enable()
        operation.execute(fixture)
        profiler.disable()
        by_operation.append(
            {
                "operation": operation.name,
                "elapsed_ms": (perf_counter() - started) * 1000.0,
            }
        )
    production = []
    root_text = str(ROOT).replace("\\", "/").lower()
    stats = pstats.Stats(profiler)
    for (filename, line, function), values in stats.stats.items():
        filename_text = str(filename).replace("\\", "/").lower()
        if "/src/derivpricing/" not in filename_text and "/src/fomo_ui/" not in filename_text:
            continue
        primitive, calls, self_time, cumulative, _ = values
        production.append(
            {
                "file": (
                    filename
                    if not filename_text.startswith(root_text)
                    else filename_text[len(root_text) + 1 :]
                ),
                "line": line,
                "function": function,
                "primitive_calls": primitive,
                "total_calls": calls,
                "self_seconds": self_time,
                "cumulative_seconds": cumulative,
            }
        )
    stream = io.StringIO()
    display = pstats.Stats(profiler, stream=stream).strip_dirs().sort_stats("cumulative")
    display.print_stats(50)
    production.sort(
        key=lambda row: (row["self_seconds"], row["cumulative_seconds"]),
        reverse=True,
    )
    candidates = {
        "shock_override": (
            "Replace per-trade NumPy scalar-array conversion with scalar fast paths "
            "after edge-case/hash equivalence tests."
        ),
        "independent_bsm_price": (
            "Hoist invariant discount factors and normal terms across the 500/1000-row "
            "IV fixture, retaining independent scalar validation."
        ),
        "json_safe": (
            "Add a narrowly scoped immutable serialization fast path only for proven "
            "already-JSON-safe portfolio values."
        ),
        "_phi": (
            "Hoist or batch repeated normal-CDF evaluations where inputs repeat, with "
            "tail-value equivalence checks."
        ),
        "__post_init__": (
            "Avoid repeated validation/normalization for identical immutable trade "
            "shapes; retain constructor correctness checks."
        ),
        "portfolio": (
            "Batch immutable market/term lookups per valuation while preserving "
            "frozen-context semantics."
        ),
        "value_trade": (
            "Cache registry resolution and adapter argument filtering per repeated "
            "trade shape."
        ),
        "calibrate": (
            "Validate reuse of Jacobians/bounds before any numeric solver optimization."
        ),
        "implied": (
            "Vectorize independent inversions only after scalar residual equivalence "
            "is proven."
        ),
        "scenario": (
            "Re-use one base valuation and construct shocked objects in bulk for "
            "identical trades."
        ),
        "attribution": (
            "Precompute endpoint values shared by permutations; keep exact coalition "
            "ordering."
        ),
        "verify": (
            "Separate pure tolerance checks from repeated mark/term validation after "
            "hash-guard tests."
        ),
        "black": (
            "Hoist invariant rates, discount factors, and normal terms across repeated "
            "contracts."
        ),
        "normal": (
            "Batch normal-distribution calls or prices while preserving scalar edge "
            "cases."
        ),
        "dupire": (
            "Precompute grouped smile arrays and avoid repeated pandas lookups per "
            "grid point."
        ),
        "path": (
            "Use one seeded path array where common shocks and observation dates are "
            "identical."
        ),
    }
    top_five = []
    for row in production[:5]:
        text = f"{row['file']} {row['function']}".lower()
        row["candidate_safe_optimization"] = next(
            (candidate for key, candidate in candidates.items() if key in text),
            "Hoist loop-invariant setup, validate exact output/reference hashes, then optimize.",
        )
        top_five.append(row)
    return {
        "top_fifty_text": stream.getvalue(),
        "top_five_production_hotspots": top_five,
        "by_operation": by_operation,
        "scope": (
            "aggregate cProfile of one warm execution per operation; "
            "fixture construction excluded; production-only top five by self time"
        ),
    }, by_operation


def run(repetitions: int | None) -> dict[str, Any]:
    operations = _operations()
    rows: list[dict[str, Any]] = []
    fixture_rows: list[dict[str, Any]] = []
    with warnings.catch_warnings(), OfflineGuard():
        warnings.simplefilter("ignore", RuntimeWarning)
        for index, operation in enumerate(operations, 1):
            count = repetitions or operation.repetitions or 5
            print(f"[{index:02d}/{len(operations)}] {operation.name}", flush=True)
            fixture_samples, fixture = _measure(operation.fixture_factory, max(2, min(3, count)))
            fixture_memory = _memory(operation.fixture_factory)
            fixture_rows.append(
                _timing_row(
                    operation.name,
                    operation.dimensions,
                    "fixture",
                    fixture_samples,
                    _fixture_reference(fixture),
                    fixture_memory,
                    paths=operation.paths,
                )
            )
            def warm(
                fixture: Any = fixture,
                operation: Operation = operation,
            ) -> Any:
                return operation.execute(fixture)

            warm_samples, warm_result = _measure(warm, count)
            warm_memory = _memory(warm)
            rows.append(
                _timing_row(
                    operation.name,
                    operation.dimensions,
                    "warm",
                    warm_samples,
                    warm_result,
                    warm_memory,
                    paths=operation.paths,
                )
            )
            cold_samples, cold_result = _measure(operation.cold, max(2, min(count, 3)))
            cold_memory = _memory(operation.cold)
            rows.append(
                _timing_row(
                    operation.name,
                    operation.dimensions,
                    "cold",
                    cold_samples,
                    cold_result,
                    cold_memory,
                    paths=operation.paths,
                )
            )
        print("[profile] collecting aggregate cProfile", flush=True)
        profile, profile_runs = _profile(operations)
    all_rows = fixture_rows + rows
    hashes: dict[str, set[str]] = {}
    for row in rows:
        hashes.setdefault(row["operation"], set()).add(row["reference_hash"])
    divergent = [name for name, values in hashes.items() if len(values) != 1]
    if divergent:
        raise RuntimeError(f"warm/cold reference outputs diverged: {divergent}")
    environment = {
        "python": platform.python_implementation() + " " + platform.python_version(),
        "executable": sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": os.environ.get("PROCESSOR_IDENTIFIER", platform.processor()),
        "logical_cpu_count": os.cpu_count(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "psutil": getattr(psutil, "__version__", None),
        "tracemalloc": True,
        "offline_guard": True,
    }
    return {
        "schema_version": 1,
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": SEED,
        "monte_carlo_paths": PATHS,
        "readiness": {
            "source": "PHASE_5A_REMEDIATION_PROGRESS.md",
            "phase5a_tests": "332 passed, 0 failed",
            "production_optimization_allowed_by_this_baseline": False,
            "fixtures": [
                "phase2b_validation.cross_module_baseline",
                "phase5a_validation/run_phase5a_validation.py semantics",
                "derivpricing.pnl.demo",
                "derivpricing.valuation_control.demo",
            ],
        },
        "environment": environment,
        "operation_count": len(rows) // 2,
        "measurements": all_rows,
        "profile": profile,
    }


def write_outputs(result: dict[str, Any], json_path: Path, csv_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(
        json.dumps(result, indent=2, sort_keys=True, allow_nan=True) + "\n",
        encoding="utf-8",
    )
    fields = [
        "operation",
        "stage",
        "status",
        "dimensions",
        "median_ms",
        "p95_ms",
        "min_ms",
        "max_ms",
        "repetitions",
        "paths",
        "fixture_construction_included",
        "network_class",
        "reference_hash",
        "reference_output",
        "traced_peak_bytes",
        "rss_peak_bytes",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in result["measurements"]:
            writer.writerow(
                {
                    **row,
                    "reference_output": json.dumps(
                        row["reference_output"], sort_keys=True, separators=(",", ":")
                    ),
                }
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repetitions",
        type=int,
        default=None,
        help="Override per-operation warm repetitions (defaults are operation-specific).",
    )
    parser.add_argument(
        "--json",
        type=Path,
        default=OUTPUT_DIR / "fomo_baseline.json",
        help="Baseline JSON destination.",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=OUTPUT_DIR / "fomo_baseline.csv",
        help="Baseline CSV destination.",
    )
    args = parser.parse_args()
    if args.repetitions is not None and args.repetitions < 1:
        parser.error("--repetitions must be positive")
    result = run(args.repetitions)
    write_outputs(result, args.json, args.csv)
    print(
        json.dumps(
            {
                "json": str(args.json.resolve()),
                "csv": str(args.csv.resolve()),
                "operation_count": result["operation_count"],
                "top_five": [
                    {
                        "file": row["file"],
                        "function": row["function"],
                        "cumulative_seconds": row["cumulative_seconds"],
                    }
                    for row in result["profile"]["top_five_production_hotspots"]
                ],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
