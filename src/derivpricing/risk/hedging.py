"""Dynamic GBM hedging and a self-reconciling transaction ledger."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import exp, isfinite, sqrt
from typing import Any, Callable

import numpy as np

from ._common import RiskTarget, as_engine
from .scenarios import MarketScenario, scenario_value

DeltaFunction = Callable[[float, float], float]
ValueFunction = Callable[[float, float], float]


@dataclass(frozen=True)
class HedgeTransaction:
    path: int
    time: float
    ticker: str
    quantity: float
    price: float
    fee: float
    cash_flow: float
    cash_balance: float
    hedge_quantity: float

    @property
    def notional(self) -> float:
        return self.quantity * self.price


@dataclass
class HedgeLedger:
    """One-asset self-financing cash and hedge-accounting ledger."""

    ticker: str
    cash: float = 0.0
    hedge_quantity: float = 0.0
    transaction_cost_bps: float = 0.0
    path: int = 0
    transactions: list[HedgeTransaction] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isfinite(float(self.transaction_cost_bps)) or self.transaction_cost_bps < 0:
            raise ValueError("transaction_cost_bps must be finite and nonnegative")

    def accrue(self, rate: float, time: float) -> float:
        factor = exp(float(rate) * float(time))
        self.cash *= factor
        return float(self.cash)

    def trade(self, quantity: float, price: float, time: float = 0.0) -> HedgeTransaction:
        quantity = float(quantity)
        price = float(price)
        if not isfinite(quantity) or quantity == 0:
            raise ValueError("transaction quantity must be finite and nonzero")
        if not isfinite(price) or price <= 0:
            raise ValueError("transaction price must be finite and positive")
        fee = abs(quantity) * price * float(self.transaction_cost_bps) / 10_000.0
        flow = -quantity * price - fee
        self.cash += flow
        self.hedge_quantity += quantity
        transaction = HedgeTransaction(
            path=self.path,
            time=float(time),
            ticker=self.ticker,
            quantity=quantity,
            price=price,
            fee=fee,
            cash_flow=flow,
            cash_balance=float(self.cash),
            hedge_quantity=float(self.hedge_quantity),
        )
        self.transactions.append(transaction)
        return transaction

    def rebalance(
        self,
        target_quantity: float,
        price: float,
        time: float = 0.0,
        *,
        tolerance: float = 1e-12,
    ) -> HedgeTransaction | None:
        quantity = float(target_quantity) - self.hedge_quantity
        if abs(quantity) <= tolerance:
            return None
        return self.trade(quantity, price, time)

    def value(self, spot: float, target_value: float = 0.0) -> float:
        return float(self.cash + self.hedge_quantity * float(spot) + float(target_value))

    @property
    def transaction_costs(self) -> float:
        return float(sum(item.fee for item in self.transactions))


@dataclass(frozen=True)
class DynamicHedgeResult:
    terminal_pnl: np.ndarray
    transaction_costs: np.ndarray
    terminal_spots: np.ndarray
    ledgers: tuple[HedgeLedger, ...] = field(repr=False)
    spots: np.ndarray | None = field(default=None, repr=False)

    @property
    def mean_pnl(self) -> float:
        return float(np.mean(self.terminal_pnl))

    @property
    def pnl_std(self) -> float:
        return float(np.std(self.terminal_pnl, ddof=1)) if self.terminal_pnl.size > 1 else 0.0

    @property
    def mean_cost(self) -> float:
        return float(np.mean(self.transaction_costs))

    def to_dict(self) -> dict[str, Any]:
        return {
            "mean_pnl": self.mean_pnl,
            "pnl_std": self.pnl_std,
            "mean_cost": self.mean_cost,
            "terminal_pnl": self.terminal_pnl.tolist(),
            "transaction_costs": self.transaction_costs.tolist(),
        }


def _portfolio_callbacks(
    target: RiskTarget,
    engine: Any,
    ticker: str,
    *,
    delta_step: float,
    horizon_days: float,
) -> tuple[ValueFunction, DeltaFunction]:
    base_engine = as_engine(engine)
    base_spot = float(base_engine.context.market(ticker).spot)

    def value_at(spot: float, elapsed: float) -> float:
        elapsed_days = horizon_days * elapsed
        scenario = MarketScenario(
            name="gbm-path",
            spot={ticker: float(spot) / base_spot - 1.0},
            time=elapsed_days,
            relative={"spot": True},
        )
        return scenario_value(target, base_engine, scenario)

    def delta_at(spot: float, remaining: float) -> float:
        elapsed = 1.0 - remaining
        up = value_at(spot * (1.0 + delta_step), elapsed)
        down = value_at(spot * (1.0 - delta_step), elapsed)
        return (up - down) / (2.0 * delta_step * float(spot))

    return value_at, delta_at


def simulate_gbm_hedging(
    *,
    initial_spot: float,
    rate: float,
    volatility: float,
    target_value: ValueFunction | None = None,
    target_delta: DeltaFunction | None = None,
    horizon_years: float = 1.0,
    paths: int = 1_000,
    steps: int = 252,
    seed: int | None = None,
    dividend_yield: float = 0.0,
    transaction_cost_bps: float = 0.0,
    ticker: str = "UNDERLYING",
    hedge_sign: float = -1.0,
    initial_cash: float | None = None,
    portfolio: RiskTarget | None = None,
    engine: Any = None,
    keep_paths: bool = False,
    rebalance_every: int = 1,
    delta_step: float = 1e-3,
) -> DynamicHedgeResult:
    """Simulate a delta hedge under correlated-time GBM stock dynamics.

    Callback times are elapsed fractions in ``[0, 1]``; full portfolio
    callbacks are converted internally to remaining time. A common set of
    normals drives every path's stock, target and hedge accounting.
    """
    if initial_spot <= 0 or not isfinite(initial_spot):
        raise ValueError("initial_spot must be finite and positive")
    if not isfinite(rate) or not isfinite(dividend_yield):
        raise ValueError("rate and dividend_yield must be finite")
    if volatility < 0 or not isfinite(volatility):
        raise ValueError("volatility must be finite and nonnegative")
    if horizon_years <= 0 or steps < 1 or paths < 1:
        raise ValueError("horizon_years must be positive; steps and paths at least one")
    if rebalance_every < 1:
        raise ValueError("rebalance_every must be positive")
    if portfolio is not None:
        if engine is None or target_value is not None or target_delta is not None:
            raise ValueError("portfolio mode requires engine and no value/delta callbacks")
        target_value, target_delta = _portfolio_callbacks(
            portfolio,
            engine,
            ticker,
            delta_step=delta_step,
            horizon_days=horizon_years * 365.0,
        )
        initial_spot = float(as_engine(engine).context.market(ticker).spot)
    if target_value is None or target_delta is None:
        raise ValueError("Provide target_value and target_delta callbacks or a portfolio")

    rng = np.random.default_rng(seed)
    dt = float(horizon_years) / int(steps)
    normal = rng.standard_normal((int(paths), int(steps)))
    increments = np.exp(
        (float(rate) - float(dividend_yield) - 0.5 * float(volatility) ** 2) * dt
        + float(volatility) * sqrt(dt) * normal
    )
    stocks = np.column_stack(
        (np.full(int(paths), float(initial_spot)), np.cumprod(increments, axis=1) * initial_spot)
    )
    pnl = np.empty(int(paths), dtype=float)
    costs = np.empty(int(paths), dtype=float)
    ledgers: list[HedgeLedger] = []

    for path in range(int(paths)):
        initial_target = float(target_value(float(initial_spot), 0.0))
        initial_delta = float(target_delta(float(initial_spot), 1.0))
        hedge_quantity = float(hedge_sign) * initial_delta
        cash = -initial_target if initial_cash is None else float(initial_cash)
        ledger = HedgeLedger(
            ticker=ticker,
            cash=cash,
            hedge_quantity=0.0,
            transaction_cost_bps=transaction_cost_bps,
            path=path,
        )
        if hedge_quantity:
            ledger.trade(hedge_quantity, float(initial_spot), 0.0)
        for step in range(1, int(steps) + 1):
            ledger.accrue(rate, dt)
            if step % int(rebalance_every) == 0 and step < int(steps):
                fraction = step / int(steps)
                remaining = 1.0 - fraction
                desired = float(hedge_sign) * float(
                    target_delta(float(stocks[path, step]), remaining)
                )
                ledger.rebalance(desired, float(stocks[path, step]), fraction)
        terminal_target = float(target_value(float(stocks[path, -1]), 1.0))
        pnl[path] = ledger.value(float(stocks[path, -1]), terminal_target)
        costs[path] = ledger.transaction_costs
        ledgers.append(ledger)
    return DynamicHedgeResult(
        terminal_pnl=pnl,
        transaction_costs=costs,
        terminal_spots=stocks[:, -1],
        ledgers=tuple(ledgers),
        spots=stocks if keep_paths else None,
    )


dynamic_gbm_hedging = simulate_gbm_hedging
delta_hedge = simulate_gbm_hedging


__all__ = [
    "DynamicHedgeResult",
    "HedgeLedger",
    "HedgeTransaction",
    "delta_hedge",
    "dynamic_gbm_hedging",
    "simulate_gbm_hedging",
]
