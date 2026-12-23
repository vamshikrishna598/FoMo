"""Application-facing risk analytics backed by ``derivpricing.risk``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

import numpy as np

from derivpricing.portfolio import Portfolio, PortfolioEngine
from derivpricing.risk import (
    MarketScenario,
    backtest_var,
    correlation_sensitivity,
    historical_portfolio_losses,
    historical_scenarios,
    monte_carlo_loss_distribution,
    optimize_hedge,
    portfolio_concentration,
    portfolio_greeks,
    risk_metrics,
    run_scenarios,
    simulate_gbm_hedging,
    vega_buckets,
)

from .portfolio_service import PortfolioService

GLOBAL_UNAVAILABLE_FACTORS = (
    "credit spread",
    "liquidity spread",
    "funding basis",
    "counterparty exposure",
    "jump intensity",
)


def _json(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Mapping):
        return {str(key): _json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if is_dataclass(value):
        return _json(asdict(value))
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


class RiskService:
    """Translate portfolio and risk source APIs into JSON-safe UI payloads."""

    def __init__(self, portfolios: PortfolioService) -> None:
        self.portfolios = portfolios

    @staticmethod
    def _factor_availability(**overrides: Any) -> dict[str, Any]:
        result = {
            "spot": {"available": True, "source": "portfolio market snapshot"},
            "volatility": {"available": True, "source": "portfolio repricing"},
            "rates": {"available": True, "source": "portfolio market snapshot"},
            "dividend_yield": {
                "available": True,
                "source": "portfolio market snapshot",
            },
            "correlation": {
                "available": False,
                "reason": "No correlation history or matrix was supplied.",
            },
            "historical_returns": {
                "available": False,
                "reason": "Historical factor observations must be supplied by the caller.",
            },
            **overrides,
        }
        for factor in GLOBAL_UNAVAILABLE_FACTORS:
            result[factor] = {
                "available": False,
                "reason": "Not implemented by the current portfolio risk APIs.",
            }
        return result

    def _portfolio(self, portfolio_id: str) -> Portfolio:
        return self.portfolios.get_portfolio(portfolio_id)

    def _engine(self, portfolio: Portfolio) -> PortfolioEngine:
        def market_factory(ticker: str) -> Any:
            if self.portfolios.market_factory is None:
                from derivpricing.marketdata.snapshot import MarketSnapshot

                return MarketSnapshot(ticker)
            market = self.portfolios.market_factory(ticker)
            return market[0] if isinstance(market, tuple) else market

        return PortfolioEngine(market_factory=market_factory).freeze(portfolio)

    @staticmethod
    def _tickers(portfolio: Portfolio) -> tuple[str, ...]:
        names: set[str] = set()
        for trade in portfolio.open_trades:
            names.update(trade.tickers)
            if trade.ticker:
                names.add(trade.ticker)
        return tuple(sorted(names))

    @staticmethod
    def _normalise_greeks(
        values: Mapping[str, Any],
        tickers: Sequence[str],
    ) -> dict[str, dict[str, float]]:
        result: dict[str, dict[str, float]] = {}
        for greek, value in values.items():
            if isinstance(value, Mapping):
                result[greek] = {
                    str(ticker): float(amount)
                    for ticker, amount in value.items()
                }
            elif len(tickers) == 1:
                result[greek] = {tickers[0]: float(value)}
            else:
                result[greek] = {
                    "aggregate": float(value)
                }
        return result

    @staticmethod
    def _market_value(market: Any, days: int) -> tuple[float | None, str]:
        getter = getattr(market, "get_iv", None)
        if getter is None:
            return None, "unavailable"
        try:
            spot = float(market.spot)
            return float(getter(spot, int(days))), "market implied volatility"
        except (AttributeError, TypeError, ValueError, ArithmeticError):
            return None, "market volatility unavailable"

    @staticmethod
    def _rate(market: Any, days: int, factor: str) -> tuple[float, str]:
        if factor == "rate":
            getter = getattr(market, "get_rate_with_source", None)
            fallback = getattr(market, "get_rate", None)
        else:
            getter = getattr(market, "get_dividend_yield_with_source", None)
            fallback = getattr(market, "get_dividend_yield", None)
        if getter is not None:
            value, source = getter(int(days))
            return float(value), str(source)
        if fallback is not None:
            return float(fallback(int(days))), "market snapshot"
        raise ValueError(f"{factor} is unavailable for {market.ticker}")

    def portfolio_list(self) -> list[dict[str, Any]]:
        rows = []
        for portfolio in self.portfolios.list_portfolios():
            rows.append(
                {
                    "portfolio_id": portfolio.portfolio_id,
                    "name": portfolio.name,
                    "currency": portfolio.currency,
                    "trade_count": len(portfolio.trades),
                    "open_trade_count": len(portfolio.open_trades),
                    "position_count": len(portfolio.positions()),
                }
            )
        return rows

    def overview(self, portfolio_id: str) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        valuation = engine.valuation(portfolio)
        concentration = portfolio_concentration(portfolio, engine)
        positions = []
        for position in valuation.positions:
            positions.append(
                {
                    **position.to_dict(),
                    "label": (
                        ",".join(position.tickers)
                        if position.tickers
                        else position.instrument
                    ),
                }
            )
        return _json(
            {
                "portfolio": portfolio.to_dict(),
                "valuation": valuation.to_dict(),
                "positions": positions,
                "tickers": self._tickers(portfolio),
                "concentration": concentration.to_dict(),
                "unavailable_factors": list(GLOBAL_UNAVAILABLE_FACTORS),
                "availability": self._factor_availability(),
            }
        )

    def greeks(
        self,
        portfolio_id: str,
        *,
        higher_order: bool = True,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        tickers = self._tickers(portfolio)
        values = portfolio_greeks(
            portfolio,
            engine,
            higher_order=bool(higher_order),
        )
        return _json(
            {
                "portfolio_id": portfolio_id,
                "greeks": self._normalise_greeks(values, tickers),
                "tickers": tickers,
                "method": "central finite differences with full portfolio repricing",
                "availability": self._factor_availability(),
            }
        )

    def scenarios(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        values = dict(payload or {})
        custom = values.get("scenarios")
        if custom is not None:
            scenarios = [
                MarketScenario(**dict(item)) if isinstance(item, Mapping) else item
                for item in custom
            ]
            results = run_scenarios(portfolio, engine, scenarios)
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "rows": [result.to_dict() for result in results],
                    "availability": self._factor_availability(),
                }
            )

        spot_shocks = [float(item) for item in values.get(
            "spot_shocks", (-0.10, -0.05, 0.0, 0.05, 0.10)
        )]
        vol_shocks = [float(item) for item in values.get(
            "vol_shocks", (-0.05, -0.02, 0.0, 0.02, 0.05)
        )]
        if not spot_shocks or not vol_shocks:
            raise ValueError("Scenario axes must contain at least one value")
        if len(spot_shocks) > 21 or len(vol_shocks) > 21:
            raise ValueError("Scenario axes may contain at most 21 values")
        scenarios = [
            MarketScenario(
                name=f"Spot {spot:+.1%} / Vol {vol:+.1%}",
                spot=spot,
                vol=vol,
                relative={"spot": True, "vol": False},
            )
            for vol in vol_shocks
            for spot in spot_shocks
        ]
        results = list(run_scenarios(portfolio, engine, scenarios))
        width = len(spot_shocks)
        pnl_matrix = [
            [item.pnl for item in results[index : index + width]]
            for index in range(0, len(results), width)
        ]
        loss_matrix = [
            [item.loss for item in results[index : index + width]]
            for index in range(0, len(results), width)
        ]
        return _json(
            {
                "portfolio_id": portfolio_id,
                "spot_shocks": spot_shocks,
                "vol_shocks": vol_shocks,
                "pnl_matrix": pnl_matrix,
                "loss_matrix": loss_matrix,
                "rows": [result.to_dict() for result in results],
                "method": "full portfolio revaluation",
                "availability": self._factor_availability(),
            }
        )

    def volatility_risk(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        tickers = self._tickers(portfolio)
        values = dict(payload or {})
        buckets = vega_buckets(
            portfolio,
            engine,
            step=float(values.get("step", 1e-4)),
        )
        current = {}
        days = int(values.get("days", 30))
        for ticker in tickers:
            amount, source = self._market_value(engine.context.market(ticker), days)
            current[ticker] = {
                "volatility": amount,
                "source": source,
                "available": amount is not None,
            }
        correlation = values.get("correlation")
        correlation_result = None
        correlation_reason = "No correlation matrix was supplied."
        if correlation is not None:
            if len(tickers) < 2:
                correlation_reason = "Correlation sensitivity requires two or more underlyings."
            else:
                correlation_result = correlation_sensitivity(
                    portfolio,
                    engine,
                    correlation,
                    bump=float(values.get("correlation_bump", 1e-4)),
                ).tolist()
                correlation_reason = None
        return _json(
            {
                "portfolio_id": portfolio_id,
                "days": days,
                "vega_buckets": buckets,
                "current_volatility": current,
                "tickers": tickers,
                "correlation_sensitivity": correlation_result,
                "availability": self._factor_availability(
                    correlation={
                        "available": correlation_result is not None,
                        "reason": correlation_reason,
                    }
                ),
            }
        )

    def dynamic_hedging(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        values = dict(payload or {})
        tickers = self._tickers(portfolio)
        if not tickers:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": "Dynamic hedging requires an underlying market factor.",
                    "availability": self._factor_availability(),
                }
            )
        ticker = str(values.get("ticker") or tickers[0]).upper()
        if ticker not in tickers:
            raise ValueError(f"{ticker} is not held by the portfolio")
        if len(tickers) > 1:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": (
                        "The source dynamic hedge simulator is single-underlying; "
                        "select a single-underlying portfolio."
                    ),
                    "tickers": tickers,
                    "availability": self._factor_availability(),
                }
            )
        market = engine.context.market(ticker)
        days = int(values.get("horizon_days", 5))
        horizon = days / 365.0
        rate, rate_source = self._rate(market, days, "rate")
        dividend, dividend_source = self._rate(market, days, "dividend_yield")
        supplied_vol = values.get("volatility")
        volatility, vol_source = (
            (float(supplied_vol), "caller supplied")
            if supplied_vol is not None
            else self._market_value(market, days)
        )
        if volatility is None:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": "Market volatility is unavailable for the hedge horizon.",
                    "availability": self._factor_availability(
                        volatility={"available": False, "reason": vol_source}
                    ),
                }
            )
        result = simulate_gbm_hedging(
            initial_spot=float(market.spot),
            rate=rate,
            dividend_yield=dividend,
            volatility=volatility,
            horizon_years=horizon,
            paths=min(int(values.get("paths", 100)), 2_000),
            steps=min(int(values.get("steps", max(2, days))), 252),
            seed=int(values["seed"]) if values.get("seed") is not None else 7,
            transaction_cost_bps=float(values.get("transaction_cost_bps", 5.0)),
            ticker=ticker,
            portfolio=portfolio,
            engine=engine,
            keep_paths=True,
            rebalance_every=int(values.get("rebalance_every", 1)),
        )
        payload = result.to_dict()
        payload.update(
            {
                "portfolio_id": portfolio_id,
                "available": True,
                "ticker": ticker,
                "horizon_days": days,
                "rate": rate,
                "dividend_yield": dividend,
                "volatility": volatility,
                "terminal_spots": result.terminal_spots,
                "paths": (
                    result.spots[:20].tolist() if result.spots is not None else []
                ),
                "sources": {
                    "rate": rate_source,
                    "dividend_yield": dividend_source,
                    "volatility": vol_source,
                },
                "availability": self._factor_availability(),
            }
        )
        return _json(payload)

    def concentration(self, portfolio_id: str) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        result = portfolio_concentration(portfolio, engine)
        return _json(
            {
                "portfolio_id": portfolio_id,
                "metrics": result.to_dict(),
                "availability": self._factor_availability(),
            }
        )

    def var_es(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        values = dict(payload or {})
        confidence = float(values.get("confidence", 0.99))
        tickers = self._tickers(portfolio)
        if not tickers:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": "VaR simulation requires an underlying market factor.",
                    "availability": self._factor_availability(),
                }
            )
        supplied = values.get("volatilities")
        if supplied is None:
            volatilities = {}
            sources = {}
            for ticker in tickers:
                amount, source = self._market_value(
                    engine.context.market(ticker),
                    int(values.get("horizon_days", 1)),
                )
                if amount is not None:
                    volatilities[ticker] = amount
                    sources[ticker] = source
            missing = sorted(set(tickers) - set(volatilities))
            if missing:
                return _json(
                    {
                        "portfolio_id": portfolio_id,
                        "available": False,
                        "reason": "Market volatility is unavailable for "
                        + ", ".join(missing)
                        + ". Supply volatilities explicitly.",
                        "unavailable_factors": missing,
                        "availability": self._factor_availability(
                            volatility={
                                "available": False,
                                "reason": "Missing market volatility observations.",
                            }
                        ),
                    }
                )
        else:
            volatilities = supplied
            sources = {str(item): "caller supplied" for item in tickers}
        try:
            distribution = monte_carlo_loss_distribution(
                portfolio,
                engine,
                volatilities=volatilities,
                means=values.get("means", 0.0),
                correlation=values.get("correlation"),
                horizon_years=float(values.get(
                    "horizon_years",
                    int(values.get("horizon_days", 1)) / 252.0,
                )),
                samples=min(int(values.get("samples", 1_000)), 10_000),
                seed=int(values.get("seed", 7)),
            )
        except ValueError as error:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": str(error),
                    "unavailable_factors": ["correlation"],
                    "availability": self._factor_availability(
                        correlation={"available": False, "reason": str(error)}
                    ),
                }
            )
        metrics = risk_metrics(distribution.losses, confidence)
        return _json(
            {
                "portfolio_id": portfolio_id,
                "available": True,
                "method": "Monte Carlo full revaluation with GBM spot factors",
                "metrics": metrics.to_dict(),
                "losses": distribution.losses,
                "sample_mean": distribution.mean,
                "sample_std": distribution.std,
                "sources": {
                    **sources,
                    "correlation": distribution.metadata.get(
                        "correlation_metadata", {}
                    ),
                },
                "availability": self._factor_availability(
                    correlation={
                        "available": True,
                        "source": distribution.metadata.get("correlation_source"),
                    }
                ),
            }
        )

    def historical_stress(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        values = dict(payload or {})
        returns = values.get("returns")
        if returns is None:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": (
                        "Historical return observations are unavailable from the "
                        "portfolio API. Supply returns to run source historical risk."
                    ),
                    "unavailable_factors": ["historical_returns"],
                    "availability": self._factor_availability(),
                }
            )
        tickers = tuple(values.get("tickers") or self._tickers(portfolio))
        factor = str(values.get("factor", "spot"))
        if factor != "spot":
            raise ValueError(
                "Historical portfolio full revaluation currently supports the spot factor"
            )
        scenarios = historical_scenarios(
            returns,
            tickers or None,
            factor=factor,
        )
        losses = historical_portfolio_losses(
            portfolio,
            engine,
            returns,
            tickers=tickers or None,
        )
        metrics = risk_metrics(losses, float(values.get("confidence", 0.99)))
        rows = [
            {
                "date": scenario.date,
                "factor": scenario.factor,
                "shocks": scenario.shocks,
                "loss": losses[index],
            }
            for index, scenario in enumerate(scenarios)
        ]
        if values.get("worst") is not None:
            count = int(values["worst"])
            if count < 1:
                raise ValueError("worst must be positive")
            rows = sorted(rows, key=lambda row: row["loss"], reverse=True)[:count]
        return _json(
            {
                "portfolio_id": portfolio_id,
                "available": True,
                "rows": rows,
                "metrics": metrics.to_dict(),
                "method": "historical full portfolio revaluation",
                "availability": self._factor_availability(
                    historical_returns={
                        "available": True,
                        "source": "caller supplied observations",
                    }
                ),
            }
        )

    def hedge_optimizer(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        portfolio = self._portfolio(portfolio_id)
        engine = self._engine(portfolio)
        values = dict(payload or {})
        tickers = self._tickers(portfolio)
        if values.get("sensitivities") is None:
            if not tickers:
                return _json(
                    {
                        "portfolio_id": portfolio_id,
                        "available": False,
                        "reason": "No market exposure is available to optimize.",
                        "availability": self._factor_availability(),
                    }
                )
            raw = self._normalise_greeks(
                portfolio_greeks(portfolio, engine, higher_order=False),
                tickers,
            )
            sensitivities = np.eye(len(tickers))
            current = [raw["delta"][ticker] for ticker in tickers]
            instrument_labels = [f"{ticker} stock" for ticker in tickers]
            factor_labels = [f"{ticker} delta" for ticker in tickers]
            sources = "Full-revaluation portfolio delta; unit stock hedge"
        else:
            sensitivities = np.asarray(values["sensitivities"], dtype=float)
            if sensitivities.ndim == 1:
                sensitivities = sensitivities.reshape(1, -1)
            if values.get("current_exposure") is None:
                raise ValueError("current_exposure is required with custom sensitivities")
            current = values["current_exposure"]
            instrument_labels = values.get(
                "instrument_labels",
                [f"Hedge {index + 1}" for index in range(sensitivities.shape[1])],
            )
            factor_labels = values.get(
                "factor_labels",
                [f"Factor {index + 1}" for index in range(sensitivities.shape[0])],
            )
            sources = "Caller-supplied sensitivities"
        result = optimize_hedge(
            sensitivities,
            current,
            target_exposure=values.get("target_exposure", 0.0),
            covariance=values.get("covariance"),
            transaction_costs=values.get("transaction_costs"),
            regularization=float(values.get("regularization", 1e-10)),
            bounds=values.get("bounds"),
            initial=values.get("initial"),
        )
        return _json(
            {
                "portfolio_id": portfolio_id,
                "available": True,
                "instruments": instrument_labels,
                "factors": factor_labels,
                "quantities": result.quantities,
                "objective": result.objective,
                "residual": result.residual,
                "success": result.success,
                "message": result.message,
                "sources": sources,
                "availability": self._factor_availability(),
            }
        )

    def backtest(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._portfolio(portfolio_id)
        values = dict(payload or {})
        realized_pnl = values.get("realized_pnl")
        limit = values.get("var")
        if realized_pnl is None or limit is None:
            return _json(
                {
                    "portfolio_id": portfolio_id,
                    "available": False,
                    "reason": (
                        "Backtesting requires realized P&L and corresponding VaR limits; "
                        "the portfolio API does not store a time series."
                    ),
                    "unavailable_factors": ["realized_pnl", "historical_var_limits"],
                    "availability": self._factor_availability(
                        historical_returns={
                            "available": False,
                            "reason": "No realized P&L or VaR history was supplied.",
                        }
                    ),
                }
            )
        result = backtest_var(
            realized_pnl,
            limit,
            confidence=float(values.get("confidence", 0.99)),
            significance=float(values.get("significance", 0.05)),
        )
        return _json(
            {
                "portfolio_id": portfolio_id,
                "available": True,
                "result": result.to_dict(),
                "exceptions": result.exception_mask,
                "availability": self._factor_availability(),
            }
        )
