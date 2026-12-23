"""Original-versus-optimized comparisons for the remaining Phase 5 hotspots."""

# ruff: noqa: E402

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from dataclasses import replace
from hashlib import sha256
from math import exp, isfinite
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from profile_fomo_baseline import (  # type: ignore[import-not-found]
    PATHS,
    OfflineGuard,
    _market_fixture,
    _portfolio_fixture,
    _scaled_path_trade,
)

from derivpricing.instruments.equity.autocallable import Autocallable, AutocallResult
from derivpricing.portfolio.models import Portfolio, Position, Trade
from derivpricing.risk import MarketScenario, run_scenario
from derivpricing.risk import scenarios as scenario_module
from derivpricing.risk._common import named_value


def _reference_positions(
    portfolio: Portfolio, *, include_flat: bool = False
) -> list[Position]:
    grouped: dict[tuple[Any, ...], list[Trade]] = {}
    for trade in portfolio.trades:
        if trade.is_open:
            grouped.setdefault(trade.position_key(), []).append(trade)
    positions = [Position.from_trades(items) for items in grouped.values()]
    return [position for position in positions if include_flat or not position.is_flat]


def _reference_shock_trade(trade: Any, scenario: MarketScenario) -> Any:
    if not trade.is_open:
        return trade
    terms = dict(trade.terms)
    if scenario.time:
        if "days" in terms:
            original_days = terms["days"]
            shocked_days = float(original_days) - float(scenario.time)
            if shocked_days < 0:
                raise ValueError("Time shock cannot exceed remaining contract days")
            terms["days"] = (
                int(shocked_days) if isinstance(original_days, int) else shocked_days
            )
    pricing = dict(trade.pricing)
    if scenario.correlation is not None:
        pricing["correlation"] = scenario.correlation
    if scenario.credit:
        credit = float(named_value(scenario.credit, trade.ticker or "DEFAULT"))
        pricing["spread"] = float(pricing.get("spread", 0.0)) + credit
    names = tuple(trade.tickers or (trade.ticker,))

    def shock_override(key: str, factor: str, *, relative: bool) -> None:
        if key not in pricing:
            return
        raw_value = pricing[key]
        raw_shock = getattr(scenario, factor)
        if np.isscalar(raw_value) and len(names) == 1:
            result = (
                float(raw_value) * (1.0 + float(named_value(raw_shock, names[0])))
                if relative
                else float(raw_value) + float(named_value(raw_shock, names[0]))
            )
            if not isfinite(float(result)):
                raise ValueError(f"Scenario produces a non-finite {key} override")
            if key in {"spot", "vol", "vols"} and result <= 0:
                raise ValueError(f"Scenario produces a nonpositive {key} override")
            if key == "dividend_yield" and result < 0:
                raise ValueError("A scenario dividend yield cannot be negative")
            pricing[key] = float(result)
            return
        values = np.asarray(raw_value, dtype=float)
        shocks = np.asarray(
            [float(named_value(raw_shock, ticker)) for ticker in names],
            dtype=float,
        )
        if values.ndim == 0:
            if factor == "rate" and len(shocks) > 1:
                nonzero = np.unique(shocks[np.abs(shocks) > 1e-15])
                if len(nonzero) > 1:
                    raise ValueError(
                        "A common rate override cannot represent ticker-specific shocks"
                    )
                shocks = float(nonzero[0] if len(nonzero) else 0.0)
            elif len(shocks) > 1:
                values = np.full(len(names), float(values))
            else:
                shocks = float(shocks[0])
        elif values.shape != shocks.shape:
            raise ValueError(f"{key} override must match the trade underlyings")
        result = values * (1.0 + shocks) if relative else values + shocks
        if not np.isfinite(result).all():
            raise ValueError(f"Scenario produces a non-finite {key} override")
        if key in {"spot", "vol", "vols"} and np.any(result <= 0):
            raise ValueError(f"Scenario produces a nonpositive {key} override")
        if key == "dividend_yield" and np.any(result < 0):
            raise ValueError("A scenario dividend yield cannot be negative")
        pricing[key] = result.item() if result.ndim == 0 else tuple(result.tolist())

    spot_relative = bool(scenario.relative.get("spot", True))
    shock_override("spot", "spot", relative=spot_relative)
    shock_override("rate", "rate", relative=bool(scenario.relative.get("rate", False)))
    shock_override(
        "dividend_yield",
        "dividend_yield",
        relative=bool(scenario.relative.get("dividend_yield", False)),
    )
    shock_override(
        "q",
        "dividend_yield",
        relative=bool(scenario.relative.get("dividend_yield", False)),
    )
    for key in ("vol", "vols"):
        if key in pricing:
            shock_override(
                key,
                "vol",
                relative=bool(scenario.relative.get("vol", False)),
            )
    return replace(trade, terms=terms, pricing=pricing)


def _active_autocall_evaluate(
    self: Autocallable,
    levels: Any,
    size: int,
    rate: float,
    trace: bool = False,
) -> AutocallResult:
    if trace:
        raise NotImplementedError("candidate benchmark is for batch paths only")
    alive = np.ones(size, bool)
    hit = np.full(size, self.already_hit, dtype=bool)
    arrears = np.full(size, self.missed_coupons, dtype=int)
    units = np.zeros(size)
    principal = np.zeros(size)
    calls: list[float] = []
    i, life = 0, 0.0
    maturity_loss_probability = 0.0
    for day, worst in zip(self._dates(), levels):
        final = day == self.observation_days[-1]
        active = np.flatnonzero(alive)
        if final or self.monitoring != "maturity":
            hit[active] |= worst[active] <= self.knock_in
        if day != self.observation_days[i]:
            continue
        eligible = worst[active] >= self.coupon_barrier
        paid = np.where(eligible, arrears[active] + 1, 0)
        if self.memory:
            arrears[active] = np.where(eligible, 0, arrears[active] + 1)
        discount = exp(-rate * day / 365)
        units[active] += discount * paid
        if final:
            redeem = active
            loss = hit[active] & (worst[active] < 1)
            maturity_loss_probability = float(loss.sum() / size)
            fraction = np.where(loss, worst[active], 1.0)
        else:
            redeem = (
                active[worst[active] >= self.call_barrier[i]]
                if i + 1 >= self.first_call
                else np.empty(0, dtype=int)
            )
            calls.append(float(len(redeem) / size))
            fraction = 1.0
        principal[redeem] += discount * self.notional * fraction
        life += day / 365 * (len(redeem) / size)
        if not final:
            alive[redeem] = False
        i += 1
    coupons = self.notional * self.coupon * units
    pv = principal + coupons
    annuity = self.notional * units.mean()
    fair = float((self.notional - principal.mean()) / annuity) if annuity > 0 else None
    se = float(pv.std(ddof=1) / np.sqrt(size)) if np.ptp(pv) else 0.0
    return AutocallResult(
        float(pv.mean()),
        se,
        size,
        float(coupons.mean()),
        float(principal.mean()),
        tuple(calls),
        float(alive.mean()),
        maturity_loss_probability,
        float(life),
        fair,
    )


def _digest(value: Any) -> str:
    return sha256(repr(value).encode("utf-8")).hexdigest()


def _time(call: Callable[[], Any], repetitions: int) -> tuple[float, Any]:
    samples = []
    result = None
    for _ in range(repetitions):
        started = perf_counter()
        result = call()
        samples.append((perf_counter() - started) * 1000)
    return statistics.median(samples), result


def _row(
    operation: str,
    original: tuple[float, Any],
    optimized: tuple[float, Any],
    *,
    decision: str,
) -> dict[str, Any]:
    exact = _digest(original[1]) == _digest(optimized[1])
    if not exact and decision == "accepted":
        raise AssertionError(f"{operation} changed its financial result")
    return {
        "operation": operation,
        "original_ms": original[0],
        "optimized_ms": optimized[0],
        "speedup": original[0] / optimized[0],
        "exact_output": exact,
        "decision": decision,
    }


def compare(repetitions: int) -> list[dict[str, Any]]:
    fixture = _portfolio_fixture(500)
    scenario = MarketScenario(
        name="phase5",
        spot={"ALPHA": -0.05},
        vol={"ALPHA": 0.03},
        rate=0.001,
        dividend_yield=0.002,
    )
    rows = []
    original_value = _time(
        lambda: sum(
            fixture["engine"].value_position(position)
            for position in _reference_positions(fixture["portfolio"])
        ),
        repetitions,
    )
    optimized_value = _time(
        lambda: fixture["engine"].value(fixture["portfolio"]), repetitions
    )
    rows.append(
        _row(
            "portfolio_value_500_repeated_position",
            original_value,
            optimized_value,
            decision="accepted",
        )
    )

    original_shock = scenario_module._shock_trade
    original_portfolio_positions = Portfolio.positions
    try:
        scenario_module._shock_trade = _reference_shock_trade
        Portfolio.positions = lambda self, include_flat=False: _reference_positions(
            self, include_flat=include_flat
        )
        scenario_reference = _time(
            lambda: run_scenario(
                fixture["portfolio"], fixture["engine"], scenario
            ),
            repetitions,
        )
    finally:
        scenario_module._shock_trade = original_shock
        Portfolio.positions = original_portfolio_positions
    scenario_optimized = _time(
        lambda: run_scenario(fixture["portfolio"], fixture["engine"], scenario),
        repetitions,
    )
    rows.append(
        _row(
            "portfolio_scenario_500_scalar_copy_grouping",
            scenario_reference,
            scenario_optimized,
            decision="accepted",
        )
    )

    market = _market_fixture()
    trade = next(item for item in market["trades"] if item.instrument == "autocallable")
    from derivpricing.portfolio.registry import value_trade
    original_evaluate = Autocallable._evaluate
    try:
        autocall_reference = _time(
            lambda: value_trade(_scaled_path_trade(trade), market["engine"].context),
            max(3, repetitions // 2),
        )
        Autocallable._evaluate = _active_autocall_evaluate
        autocall_candidate = _time(
            lambda: value_trade(_scaled_path_trade(trade), market["engine"].context),
            max(3, repetitions // 2),
        )
    finally:
        Autocallable._evaluate = original_evaluate
    rows.append(
        _row(
            f"autocallable_active_paths_{PATHS}",
            autocall_reference,
            autocall_candidate,
            decision="rejected_regression",
        )
    )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repetitions", type=int, default=10)
    parser.add_argument("--json", type=Path, default=Path("benchmarks/local_remaining.json"))
    parser.add_argument("--csv", type=Path, default=Path("benchmarks/local_remaining.csv"))
    args = parser.parse_args()
    with OfflineGuard():
        rows = compare(args.repetitions)
    args.json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    with args.csv.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(
            f"{row['operation']}: {row['speedup']:.3f}x, "
            f"{row['original_ms']:.3f} -> {row['optimized_ms']:.3f} ms, "
            f"{row['decision']}, exact={row['exact_output']}"
        )


if __name__ == "__main__":
    main()
