"""Full-revaluation scenario analysis for portfolio-model targets."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Any, Iterable, Mapping

import numpy as np

from derivpricing.portfolio import FrozenMarketContext, PortfolioEngine

from ._common import RiskTarget, as_engine, map_trade, named_value, target_tickers

ShockValue = float | Mapping[str, float]


@dataclass(frozen=True)
class MarketScenario:
    """One set of market-factor shocks.

    Spot, volatility and correlation shocks are relative by default. Rate and
    dividend shocks are additive decimal shocks. Set ``relative`` for the
    per-factor interpretation needed by a caller.
    """

    name: str = "scenario"
    spot: ShockValue = 0.0
    vol: ShockValue = 0.0
    rate: ShockValue = 0.0
    dividend_yield: ShockValue = 0.0
    credit: ShockValue = 0.0
    correlation: Any = None
    time: float = 0.0
    relative: Mapping[str, bool] = field(
        default_factory=lambda: {"spot": True, "vol": False}
    )
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("scenario name must be non-empty")
        if not isfinite(float(self.time)):
            raise ValueError("scenario time shock must be finite")
        if isinstance(self.relative, bool):
            object.__setattr__(
                self,
                "relative",
                {
                    "spot": self.relative,
                    "vol": self.relative,
                    "rate": self.relative,
                    "dividend_yield": self.relative,
                },
            )


Scenario = MarketScenario


@dataclass(frozen=True)
class ScenarioResult:
    scenario: MarketScenario
    base_value: float
    shocked_value: float
    pnl: float
    market_loads: Mapping[str, int] = field(default_factory=dict)

    @property
    def value(self) -> float:
        return self.shocked_value

    @property
    def loss(self) -> float:
        return -self.pnl

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario.name,
            "base_value": self.base_value,
            "shocked_value": self.shocked_value,
            "pnl": self.pnl,
            "market_loads": dict(self.market_loads),
        }


class _ShockedMarket:
    def __init__(self, market: Any, scenario: MarketScenario, ticker: str) -> None:
        self._market = market
        self.ticker = ticker
        self._rate_shock = float(named_value(scenario.rate, ticker))
        self._dividend_shock = float(named_value(scenario.dividend_yield, ticker))
        self._vol_shock = float(named_value(scenario.vol, ticker))
        self._vol_relative = bool(scenario.relative.get("vol", False))
        spot_shock = float(named_value(scenario.spot, ticker))
        spot_relative = bool(scenario.relative.get("spot", True))
        base_spot = float(market.spot)
        self.spot = base_spot * (1.0 + spot_shock) if spot_relative else base_spot + spot_shock
        if self.spot <= 0 or not isfinite(self.spot):
            raise ValueError(f"{scenario.name} produces an invalid spot for {ticker}")
        self.resolved_market_inputs = dict(
            getattr(market, "resolved_market_inputs", {}) or {}
        )
        self.data_sources = dict(getattr(market, "data_sources", {}) or {})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._market, name)

    def get_rate(self, days: Any) -> float:
        return float(self._market.get_rate(days)) + self._rate_shock

    def get_rate_with_source(self, days: Any) -> tuple[float, str]:
        value = self.get_rate(days)
        return value, "scenario"

    def get_dividend_yield(self, days: Any) -> float:
        value = float(self._market.get_dividend_yield(days)) + self._dividend_shock
        if value < 0:
            raise ValueError("A scenario dividend yield cannot be negative")
        return value

    def get_dividend_yield_with_source(self, days: Any) -> tuple[float, str]:
        return self.get_dividend_yield(days), "scenario"

    def get_iv(self, *args: Any, **kwargs: Any) -> float:
        original = float(self._market.get_iv(*args, **kwargs))
        shocked = (
            original * (1.0 + self._vol_shock)
            if self._vol_relative
            else original + self._vol_shock
        )
        if shocked <= 0 or not isfinite(shocked):
            raise ValueError("A scenario volatility must remain positive")
        return shocked


def _shock_trade(trade: Any, scenario: MarketScenario) -> Any:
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
                int(shocked_days)
                if isinstance(original_days, int)
                else shocked_days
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
        if isinstance(raw_value, (int, float)) and len(names) == 1:
            value = float(raw_value)
            shock = float(named_value(raw_shock, names[0]))
            result = value * (1.0 + shock) if relative else value + shock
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

    shock_override(
        "spot",
        "spot",
        relative=bool(scenario.relative.get("spot", True)),
    )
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
        if key not in pricing:
            continue
        shock_override(
            key,
            "vol",
            relative=bool(scenario.relative.get("vol", False)),
        )
    # The source Trade has already passed all constructor validation.  Scenario
    # construction only replaces these two validated mappings; copying avoids
    # serializing and normalizing every unchanged ticket field for large books.
    shocked = copy(trade)
    object.__setattr__(shocked, "terms", terms)
    object.__setattr__(shocked, "pricing", pricing)
    return shocked


def shocked_engine(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    scenario: MarketScenario | Mapping[str, Any],
) -> tuple[PortfolioEngine, RiskTarget]:
    """Build a full-revaluation engine and target for a scenario."""
    scenario = coerce_scenario(scenario)
    base_engine = as_engine(engine)
    tickers = target_tickers(target, base_engine)
    if scenario.correlation is not None:
        from derivpricing.instruments.equity.market_adapter import (
            validate_correlation,
        )

        correlation = scenario.correlation
        details = dict(correlation) if isinstance(correlation, Mapping) else {}
        ordered = details.get("ticker_order") or details.get("tickers")
        if ordered is not None and tuple(
            str(item).strip().upper() for item in ordered
        ) != tuple(tickers):
            raise ValueError("Scenario correlation order does not match target order")
        value = (
            details.get("matrix", details.get("value")) if details else correlation
        )
        scenario = replace(
            scenario,
            correlation=validate_correlation(
                value,
                expected_size=len(tickers),
                reject_near_singular=False,
            ),
            metadata={
                **dict(scenario.metadata),
                "correlation_source": "scenario",
                "correlation_ticker_order": tickers,
            },
        )
    markets = {
        ticker: _ShockedMarket(base_engine.context.market(ticker), scenario, ticker)
        for ticker in tickers
    }
    base_correlations = dict(
        getattr(base_engine.context, "_correlations", {}) or {}
    )
    base_metadata = dict(
        getattr(base_engine.context, "_correlation_metadata", {}) or {}
    )
    correlations = {
        key: {
            **base_metadata.get(key, {}),
            "matrix": value,
            "ticker_order": key,
        }
        for key, value in base_correlations.items()
    }
    if scenario.correlation is not None and len(tickers) > 1:
        correlations[tickers] = scenario.correlation
    elif scenario.correlation is not None and len(tickers) == 1:
        correlations[tickers] = [[1.0]]
    return (
        PortfolioEngine(
            markets=markets,
            as_of=base_engine.context.as_of,
            correlations=correlations,
            pricing=base_engine.pricing,
        ),
        map_trade(target, lambda trade: _shock_trade(trade, scenario)),
    )


def coerce_scenario(
    scenario: MarketScenario | Mapping[str, Any] | str,
) -> MarketScenario:
    if isinstance(scenario, MarketScenario):
        return scenario
    if isinstance(scenario, str):
        return MarketScenario(name=scenario)
    if not isinstance(scenario, Mapping):
        raise TypeError("scenario must be a MarketScenario or mapping")
    values = dict(scenario)
    aliases = {
        "spot_shocks": "spot",
        "volatility": "vol",
        "volatility_shocks": "vol",
        "rate_shocks": "rate",
        "dividend_shocks": "dividend_yield",
        "correlation_shock": "correlation",
        "time_shock": "time",
    }
    for source, destination in aliases.items():
        if source in values and destination not in values:
            values[destination] = values.pop(source)
    return MarketScenario(**values)


def scenario_value(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    scenario: MarketScenario | Mapping[str, Any],
) -> float:
    shocked, shocked_target = shocked_engine(target, engine, scenario)
    return float(shocked.value(shocked_target))


def bump_and_revalue(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    factor: str,
    bump: float,
    *,
    ticker: str | None = None,
    relative: bool | None = None,
) -> float:
    """Value a target after one additive or relative risk-factor bump."""
    factor = str(factor).lower().replace("_", "")
    aliases = {
        "spot": "spot",
        "s": "spot",
        "vol": "vol",
        "volatility": "vol",
        "vega": "vol",
        "rate": "rate",
        "rho": "rate",
        "dividendyield": "dividend_yield",
        "yield": "dividend_yield",
        "time": "time",
    }
    canonical = aliases.get(factor)
    if canonical is None:
        raise ValueError(f"Unsupported risk factor: {factor}")
    amount: float | dict[str, float] = float(bump)
    if ticker:
        amount = {str(ticker).upper(): float(bump)}
    mode: dict[str, bool] = {}
    if relative is not None:
        mode[canonical] = bool(relative)
    values = {canonical: amount, "relative": mode} if canonical != "time" else {
        canonical: amount
    }
    scenario = coerce_scenario({"name": f"{canonical}-bump", **values})
    return scenario_value(target, engine, scenario)


def run_scenario(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    scenario: MarketScenario | Mapping[str, Any],
    *,
    base_value: float | None = None,
) -> ScenarioResult:
    base_engine = as_engine(engine)
    scenario = coerce_scenario(scenario)
    base = float(base_engine.value(target) if base_value is None else base_value)
    shocked, shocked_target = shocked_engine(target, base_engine, scenario)
    value = float(shocked.value(shocked_target))
    return ScenarioResult(
        scenario=scenario,
        base_value=base,
        shocked_value=value,
        pnl=value - base,
        market_loads=shocked.context.load_calls,
    )


def run_scenarios(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    scenarios: Iterable[MarketScenario | Mapping[str, Any]],
) -> tuple[ScenarioResult, ...]:
    base_engine = as_engine(engine)
    base = float(base_engine.value(target))
    return tuple(run_scenario(target, base_engine, item, base_value=base) for item in scenarios)


def apply_scenarios(
    target: RiskTarget,
    engine: PortfolioEngine | FrozenMarketContext | Any,
    scenarios: Iterable[MarketScenario | Mapping[str, Any]],
) -> tuple[ScenarioResult, ...]:
    return run_scenarios(target, engine, scenarios)


__all__ = [
    "MarketScenario",
    "Scenario",
    "ScenarioResult",
    "apply_scenarios",
    "bump_and_revalue",
    "coerce_scenario",
    "run_scenario",
    "run_scenarios",
    "scenario_value",
    "shocked_engine",
]
