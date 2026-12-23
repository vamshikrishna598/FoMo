"""Deterministic, offline fixtures for the 18 P&L Explain cases.

The fixtures deliberately contain independent opening and closing markets,
position snapshots and event ledgers.  Answers are kept out of the calculation
path; :func:`reveal_case` is the only API that exposes expected findings.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from hashlib import sha256
from inspect import signature
from typing import Any, Iterable

import pandas as pd

from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade
from derivpricing.risk import portfolio_greeks

from .attribution import attribution_run
from .cashflows import CashEvent, contractual_cashflow_check, event_ledger
from .contracts import AttributionSettings, PnLEndpoint, PnLEndpoints, PnLRun
from .reconciliation import reconciliation_metrics

DEMO_CASES: tuple[dict[str, Any], ...] = (
    {"id": 1, "name": "European call, spot +5%"},
    {"id": 2, "name": "European option, IV +4 points"},
    {"id": 3, "name": "Spot falls while IV rises"},
    {"id": 4, "name": "Friday to Monday"},
    {"id": 5, "name": "Steeper downside skew"},
    {"id": 6, "name": "Higher basket correlation", "instrument": "basket"},
    {"id": 7, "name": "Confirmed barrier breach and recovery", "instrument": "barrier"},
    {"id": 8, "name": "Autocallable coupon paid", "instrument": "autocallable"},
    {"id": 9, "name": "Convertible spread widens", "instrument": "convertible"},
    {"id": 10, "name": "New Asian fixing", "instrument": "asian"},
    {"id": 11, "name": "Variance swap observation", "instrument": "variance_swap"},
    {"id": 12, "name": "Execution away from mid", "instrument": "equity"},
    {"id": 13, "name": "Partial position close", "instrument": "equity"},
    {"id": 14, "name": "Model change, market fixed"},
    {"id": 15, "name": "Missing submitted coupon"},
    {"id": 16, "name": "Unchanged control"},
    {"id": 17, "name": "Opposite trade errors cancel", "instrument": "equity"},
    {"id": 18, "name": "Self-financing delta hedge"},
)

EXPECTED_FINDINGS: dict[int, tuple[str, ...]] = {
    1: ("delta", "gamma", "remaining nonlinear error"),
    2: ("vega", "volga", "finite-difference repricing difference"),
    3: ("vanna", "joint spot-volatility interaction"),
    4: ("calendar theta", "financing", "surface roll convention"),
    5: ("wing vega differs from parallel ATM vega", "shape residual"),
    6: ("higher correlation raises basket dispersion dependence", "order sensitivity"),
    7: ("confirmed knock-out dominates later recovery", "lifecycle"),
    8: ("coupon cash offsets ex-coupon value", "no double count"),
    9: ("rate proxy is not an independent credit curve", "CS01 unavailable"),
    10: ("new fixing changes running average", "remaining observations"),
    11: ("realized accrual separates from remaining implied variance",),
    12: ("execution slippage separates from market movement",),
    13: ("closed lot is realized", "residual quantity remains open"),
    14: ("methodology movement is isolated from market movement",),
    15: ("independent $5 cash evidence detects submitted-ledger omission",),
    16: ("zero-move control reconciles to zero",),
    17: ("offsetting trade residuals remain visible despite zero net",),
    18: ("hedge P&L includes explicit transaction costs", "self-financing ledger"),
}

_OPEN_TIME = "2025-01-02T16:00:00+00:00"
_CLOSE_TIME = "2025-01-03T16:00:00+00:00"
_EVENT_TIME = _CLOSE_TIME


def demo_cases() -> list[dict[str, Any]]:
    """Return catalog metadata without fixture answers."""
    return [dict(case) for case in DEMO_CASES]


def reveal_case(case_id: int) -> dict[str, Any]:
    """Reveal raw fixture evidence and answer hints outside normal evaluation."""
    case = next((item for item in DEMO_CASES if item["id"] == int(case_id)), None)
    if case is None:
        raise KeyError(case_id)
    fixture = _fixture(int(case_id))
    return {
        "case_id": int(case_id),
        "expected_findings": list(EXPECTED_FINDINGS[int(case_id)]),
        "mechanism": case["name"],
        "raw_inputs": {
            "opening_trades": [trade.to_dict() for trade in fixture["opening_trades"]],
            "closing_trades": [trade.to_dict() for trade in fixture["closing_trades"]],
            "opening_snapshots": {
                ticker: _raw_market(fixture["opening_engine"].context.market(ticker))
                for ticker in fixture["opening_engine"].context.tickers
            },
            "closing_snapshots": {
                ticker: _raw_market(fixture["closing_engine"].context.market(ticker))
                for ticker in fixture["closing_engine"].context.tickers
            },
            "submitted_events": [
                __import__("dataclasses").asdict(item)
                for item in fixture["submitted_events"]
            ],
            "reference_events": [
                __import__("dataclasses").asdict(item)
                for item in fixture["reference_events"]
            ],
        },
    }


def _case(case_id: int) -> dict[str, Any]:
    result = next((item for item in DEMO_CASES if item["id"] == int(case_id)), None)
    if result is None:
        raise KeyError(case_id)
    return result


def _raw_market(market: MarketSnapshot) -> dict[str, Any]:
    chain = market._chain_override
    return _serializable(
        {
            "ticker": market.ticker,
            "snapshot_id": market.snapshot_id,
            "as_of": market.as_of,
            "spot": market.spot,
            "rate_curve": market._rate_override,
            "dividend_yield": market.dividend_yield,
            "option_chain": (
                chain.to_dict(orient="records") if chain is not None else []
            ),
            "mode": market.mode,
            "data_sources": market.data_sources,
        }
    )


def _trade(case: dict[str, Any], *, trade_id: str | None = None) -> Trade:
    instrument = case.get("instrument", "european")
    common = {
        "trade_id": trade_id or f"demo-{case['id']}-T1",
        "instrument": instrument,
        "ticker": "DEMO",
        "quantity": 2.0 if case["id"] == 13 and instrument == "equity" else 1.0,
        "side": "long",
        "entry_price": 5.0,
        "portfolio_id": f"demo-pnl-{case['id']}",
        "metadata": {"demo": True, "version": 1},
    }
    if instrument == "european":
        return Trade(
            **common,
            terms={"strike": 100.0, "days": 30, "option_type": "call"},
            pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.25},
        )
    if instrument == "equity":
        return Trade(**common, multiplier=1.0, terms={}, pricing={})
    if instrument == "basket":
        return Trade(
            **{**common, "ticker": None},
            tickers=("DEMO", "DEMO2"),
            terms={
                "strike": 100.0,
                "days": 30,
                "option_type": "call",
                "weights": (0.5, 0.5),
                "average": "geometric",
            },
            pricing={
                "vol_model": "manual",
                "vols": (0.25, 0.25),
                "correlation": [[1.0, 0.5], [0.5, 1.0]],
                "rate": 0.04,
            },
        )
    if instrument == "barrier":
        return Trade(
            **common,
            terms={
                "strike": 100.0,
                "days": 30,
                "option_type": "call",
                "barrier": 80.0,
                "barrier_type": "down_out",
                "already_hit": False,
            },
            pricing={"engine": "analytic", "vol_model": "manual", "vol": 0.25},
        )
    if instrument == "asian":
        return Trade(
            **common,
            terms={
                "strike": 100.0,
                "days": 30,
                "option_type": "call",
                "average": "geometric",
                "fixing_days": tuple(range(1, 30)),
                "past_fixings": (),
            },
            pricing={"engine": "analytic", "vol_model": "manual", "vol": 0.25},
        )
    if instrument == "variance_swap":
        return Trade(
            **common,
            multiplier=1.0,
            terms={
                "strike_vol": 0.25,
                "days": 30,
                "observations": 21,
                "notional": 1.0,
            },
            pricing={"engine": "fair_variance", "vol_model": "manual", "vol": 0.25},
        )
    if instrument == "convertible":
        return Trade(
            **common,
            multiplier=1.0,
            terms={
                "face": 100.0,
                "days": 365,
                "coupon_rate": 0.04,
                "conversion_ratio": 0.8,
            },
            pricing={
                "vol_model": "manual",
                "vol": 0.25,
                "spread": 0.015,
                "steps": 50,
            },
        )
    if instrument == "autocallable":
        return Trade(
            **common,
            multiplier=1.0,
            terms={
                "initial_spots": (100.0,),
                "observation_days": (30, 60),
                "coupon": 0.005,
                "notional": 1000.0,
                "monitoring": "observation",
                "first_call": 1,
            },
            pricing={
                "vol_model": "manual",
                "vols": (0.25,),
                "rate": 0.04,
                "paths": 200,
                "seed": 42,
            },
        )
    raise ValueError(f"Unsupported demo instrument {instrument}")


def _option_chain(case_id: int, as_of: str) -> pd.DataFrame:
    cutoff = pd.Timestamp(as_of)
    rows = []
    for days in (30, 60, 365):
        expiry = cutoff.normalize() + pd.Timedelta(days=days)
        for strike in (90.0, 100.0, 110.0):
            for option_type, premium in (("put", 2.5), ("call", 3.5)):
                rows.append(
                    {
                        "days": days,
                        "strike": strike,
                        "mid": premium + abs(strike - 100.0) * 0.01,
                        "bid": premium - 0.1,
                        "ask": premium + 0.1,
                        "option_type": option_type,
                        "expiry": expiry,
                        "contract_symbol": f"DEMO-{case_id}-{days}-{strike}-{option_type}",
                        "volume": 100,
                        "openInterest": 100,
                        "lastTradeDate": cutoff.tz_localize("UTC")
                        if cutoff.tzinfo is None
                        else cutoff,
                    }
                )
    return pd.DataFrame(rows)


def _market(
    case_id: int,
    snapshot: str,
    *,
    ticker: str = "DEMO",
    as_of: str,
    spot: float = 100.0,
    rate: float = 0.04,
    dividend: float = 0.01,
) -> MarketSnapshot:
    return MarketSnapshot(
        ticker,
        spot=float(spot),
        option_chain=_option_chain(case_id, as_of),
        rate_curve={"1M": float(rate), "2M": float(rate), "1Y": float(rate)},
        dividend_yield=float(dividend),
        as_of=as_of,
        mode="ARCHIVED",
        snapshot_id=snapshot,
        valuation_timestamp=f"{as_of}T16:00:00+00:00",
        retrieval_timestamp=f"{as_of}T16:01:00+00:00",
        source_timestamps={
            "spot": f"{as_of}T15:59:00+00:00",
            "rates": f"{as_of}T15:00:00+00:00",
            "dividend_yield": f"{as_of}T15:00:00+00:00",
        },
        data_sources={
            "spot": "offline-fixture",
            "option_chain": "offline-fixture",
            "rates": "offline-fixture-curve",
            "dividend_yield": "offline-fixture-curve",
        },
    )


def _event(
    case_id: int,
    event_type: str,
    amount: float,
    *,
    trade_id: str,
    quantity: float = 0.0,
    source: str,
) -> CashEvent:
    return CashEvent(
        event_id=f"demo-{case_id}-{event_type}-{trade_id}-{source}",
        event_type=event_type,
        event_time=_EVENT_TIME,
        trade_id=trade_id,
        source=source,
        amount=float(amount),
        quantity=float(quantity),
    )


def _roll_trade(trade: Trade, case_id: int) -> Trade:
    terms = dict(trade.terms)
    pricing = dict(trade.pricing)
    if case_id == 2:
        pricing["vol"] = 0.29
    elif case_id == 3:
        pricing["vol"] = 0.30
    elif case_id == 5:
        pricing["vol"] = 0.26
    elif case_id == 6:
        pricing["correlation"] = [[1.0, 0.8], [0.8, 1.0]]
    elif case_id == 7:
        terms["already_hit"] = True
    elif case_id == 9:
        pricing["spread"] = 0.03
    elif case_id == 10:
        terms["past_fixings"] = (100.0,)
    elif case_id == 11:
        terms["observations"] = 20
    elif case_id == 13:
        trade = replace(trade, quantity=1.0)
    elif case_id == 14:
        pricing["engine"] = "binomial"
    elif case_id in (4,):
        terms["days"] = int(terms.get("days", 30)) - 1
    elif case_id == 8:
        terms["observation_days"] = (29, 59)
    return replace(
        trade,
        terms=terms,
        pricing=pricing,
        metadata={**trade.metadata, "version": 2},
    )


def _moves(case_id: int) -> dict[str, Any]:
    if case_id == 1:
        return {"spot": 5.0}
    if case_id == 2:
        return {"vol": 0.04}
    if case_id == 3:
        return {"spot": -5.0, "vol": 0.05}
    if case_id in (4, 8, 10, 11):
        return {"time": 1.0}
    if case_id == 5:
        return {"vol": 0.01}
    if case_id == 6:
        return {"correlation": [[1.0, 0.8], [0.8, 1.0]]}
    if case_id == 7:
        return {"spot": 25.0}
    if case_id == 9:
        return {"credit": 0.015}
    if case_id == 12:
        return {"spot": 1.0}
    if case_id == 13:
        return {"spot": 3.0}
    if case_id == 18:
        return {"spot": 2.0}
    return {}


def _attribution_moves(case_id: int) -> dict[str, Any]:
    moves = dict(_moves(case_id))
    if case_id == 4:
        moves.pop("time", None)
    elif case_id == 6:
        moves.pop("correlation", None)
    elif case_id == 8:
        moves.pop("time", None)
    elif case_id == 9:
        moves.pop("credit", None)
    elif case_id in (10, 11):
        moves.pop("time", None)
    return moves


def _events(case_id: int, trades: Iterable[Trade]) -> tuple[CashEvent, ...]:
    primary = next(iter(trades)).trade_id
    if case_id == 4:
        return (_event(case_id, "financing", -0.02, trade_id=primary, source="submitted"),)
    if case_id == 8:
        return (_event(case_id, "coupon", 5.0, trade_id=primary, source="submitted"),)
    if case_id == 12:
        return (_event(case_id, "fee", -0.25, trade_id=primary, source="submitted"),)
    if case_id == 13:
        return (
            _event(
                case_id,
                "sale",
                103.0,
                trade_id=primary,
                quantity=-1.0,
                source="submitted",
            ),
        )
    return ()


def _portfolio(case_id: int, trades: Iterable[Trade]) -> Portfolio:
    return Portfolio(
        portfolio_id=f"demo-pnl-{case_id}",
        name=f"Explain challenge {case_id}",
        trades=list(trades),
    )


def _manifest(case: dict[str, Any], payload: Any) -> PnLRun:
    canonical_input = {
        "case": case,
        "opening_trades": [trade.to_dict() for trade in payload["opening_trades"]],
        "closing_trades": [trade.to_dict() for trade in payload["closing_trades"]],
        "submitted_events": [
            __import__("dataclasses").asdict(item)
            for item in payload["submitted_events"]
        ],
        "reference_events": [
            __import__("dataclasses").asdict(item)
            for item in payload["reference_events"]
        ],
        "opening_markets": [
            payload["opening_engine"].context.market(ticker).snapshot_id
            for ticker in payload["opening_engine"].context.tickers
        ],
        "closing_markets": [
            payload["closing_engine"].context.market(ticker).snapshot_id
            for ticker in payload["closing_engine"].context.tickers
        ],
    }
    canonical = json.dumps(canonical_input, sort_keys=True, default=str).encode()
    digest = sha256(canonical).hexdigest()
    case_id = int(case["id"])
    return PnLRun(
        opening_snapshot_id=f"demo-{case_id}-opening-market",
        closing_snapshot_id=f"demo-{case_id}-closing-market",
        opening_timestamp=_OPEN_TIME,
        closing_timestamp=_CLOSE_TIME,
        portfolio_id=f"demo-pnl-{case_id}",
        position_versions={"opening": 1, "closing": 2},
        trade_ids=tuple(sorted(item.trade_id for item in payload["opening_trades"])),
        cash_ledger_revision=digest[:12],
        event_ledger_revision=digest[12:24],
        model_versions=(
            {"demo-14-T1": "bsm", "demo-14-T1-close": "binomial"}
            if case_id == 14
            else {"pricing": "phase3"}
        ),
        methodology="shapley" if len(_moves(case_id)) > 1 else "sequential",
        settings={"offline": True, "case_id": case_id},
        market_sources={"all": "synthetic frozen ARCHIVED fixtures; live download disabled"},
        seed=42,
        run_id=f"phase3-demo-{case_id:02d}",
        created_at="2025-01-03T16:05:00+00:00",
        input_hash=digest,
        code_version="demo-phase3",
        demo=True,
    )


def _fixture(case_id: int) -> dict[str, Any]:
    case = _case(case_id)
    opening_trade = _trade(case)
    opening_trades = [opening_trade]
    if case_id == 17:
        opening_trades.append(
            replace(
                opening_trade,
                trade_id=f"demo-{case_id}-T2",
                side="short",
            )
        )
    if case_id == 18:
        opening_option = _trade({**case, "instrument": "european"})
        option_engine = PortfolioEngine(
            markets={
                "DEMO": _market(
                    case_id,
                    f"demo-{case_id}-hedge-market",
                    as_of="2025-01-02",
                )
            }
        )
        delta = float(
            portfolio_greeks(opening_option, option_engine, higher_order=False)["delta"]
        )
        opening_trades = [
            opening_option,
            replace(
                opening_trade,
                trade_id=f"demo-{case_id}-HEDGE",
                instrument="equity",
                ticker="DEMO",
                side="short",
                quantity=abs(delta),
                multiplier=1.0,
                terms={},
                pricing={},
            ),
        ]

    closing_trades = [_roll_trade(trade, case_id) for trade in opening_trades]
    opening_spot = 100.0
    closing_spot = opening_spot + {
        1: 5.0,
        3: -5.0,
        7: 25.0,
        12: 1.0,
        13: 3.0,
        18: 2.0,
    }.get(case_id, 0.0)
    opening_tickers = sorted(
        {ticker for trade in opening_trades for ticker in trade.tickers}
    )
    closing_tickers = sorted(
        {ticker for trade in closing_trades for ticker in trade.tickers}
    )
    assert opening_tickers == closing_tickers

    opening_markets = {
        ticker: _market(
            case_id,
            f"demo-{case_id}-opening-{ticker}",
            ticker=ticker,
            as_of="2025-01-02",
            spot=opening_spot,
        )
        for ticker in opening_tickers
    }
    closing_markets = {
        ticker: _market(
            case_id,
            f"demo-{case_id}-closing-{ticker}",
            ticker=ticker,
            as_of="2025-01-03",
            spot=closing_spot,
        )
        for ticker in closing_tickers
    }
    opening_correlation = (
        {("DEMO", "DEMO2"): [[1.0, 0.5], [0.5, 1.0]]}
        if case_id == 6
        else {}
    )
    closing_correlation = (
        {("DEMO", "DEMO2"): [[1.0, 0.8], [0.8, 1.0]]}
        if case_id == 6
        else {}
    )
    opening_engine = PortfolioEngine(
        markets=opening_markets, correlations=opening_correlation
    )
    closing_engine = PortfolioEngine(
        markets=closing_markets, correlations=closing_correlation
    )
    opening_portfolio = _portfolio(case_id, opening_trades)
    closing_portfolio = _portfolio(case_id, closing_trades)
    submitted_events = list(_events(case_id, opening_trades))
    reference_events = list(submitted_events)
    if case_id == 15:
        reference_events.append(
            _event(
                case_id,
                "coupon",
                5.0,
                trade_id=opening_trade.trade_id,
                source="contract-reference",
            )
        )

    if case_id == 18:
        option, hedge = opening_trades
        closing_option = closing_trades[0]
        closing_option_engine = PortfolioEngine(
            markets=closing_markets,
        )
        closing_delta = float(
            portfolio_greeks(closing_option, closing_option_engine, higher_order=False)[
                "delta"
            ]
        )
        desired = abs(closing_delta)
        closing_hedge = replace(
            hedge,
            quantity=desired,
            metadata={**hedge.metadata, "version": 2},
        )
        closing_trades[1] = closing_hedge
        closing_portfolio = _portfolio(case_id, closing_trades)
        submitted_events.extend(
            (
                _event(
                    case_id,
                    "sale",
                    -(
                        float(closing_hedge.signed_quantity)
                        - float(hedge.signed_quantity)
                    )
                    * closing_spot,
                    trade_id=closing_hedge.trade_id,
                    quantity=(
                        float(closing_hedge.signed_quantity)
                        - float(hedge.signed_quantity)
                    ),
                    source="submitted",
                ),
                _event(
                    case_id,
                    "fee",
                    -0.05,
                    trade_id=closing_hedge.trade_id,
                    source="submitted",
                ),
            )
        )
        reference_events = list(submitted_events)

    opening_engine.freeze(opening_portfolio)
    closing_engine.freeze(closing_portfolio)
    return {
        "case": case,
        "opening_portfolio": opening_portfolio,
        "closing_portfolio": closing_portfolio,
        "opening_trades": tuple(opening_trades),
        "closing_trades": tuple(closing_trades),
        "opening_engine": opening_engine,
        "closing_engine": closing_engine,
        "submitted_events": tuple(submitted_events),
        "reference_events": tuple(reference_events),
    }


def _desk_values(fixture: dict[str, Any]) -> tuple[float, float]:
    opening_engine = fixture["opening_engine"]
    closing_engine = fixture["closing_engine"]
    opening = float(opening_engine.value(fixture["opening_portfolio"]))
    closing = float(closing_engine.value(fixture["closing_portfolio"]))
    case_id = int(fixture["case"]["id"])
    if case_id == 14:
        stale_close = [
            replace(
                trade,
                pricing={**trade.pricing, "engine": "bsm"},
            )
            for trade in fixture["closing_trades"]
        ]
        closing = float(closing_engine.value(_portfolio(case_id, stale_close)))
    elif case_id == 17:
        error_engine = PortfolioEngine(
            markets={
                ticker: _market(
                    case_id,
                    f"demo-{case_id}-desk-mark-{ticker}",
                    ticker=ticker,
                    as_of="2025-01-03",
                    spot=102.5,
                )
                for ticker in closing_engine.context.tickers
            }
        )
        closing = float(
            error_engine.value(fixture["closing_portfolio"])
        )
    return opening, closing


def _trade_reconciliation(fixture: dict[str, Any]) -> dict[str, Any] | None:
    if int(fixture["case"]["id"]) != 17:
        return None
    opening_engine = fixture["opening_engine"]
    closing_engine = fixture["closing_engine"]
    targets: dict[str, float] = {}
    explained: dict[str, float] = {}
    for index, (opening_trade, closing_trade) in enumerate(
        zip(fixture["opening_trades"], fixture["closing_trades"], strict=True)
    ):
        error_engine = PortfolioEngine(
            markets={
                ticker: _market(
                    int(fixture["case"]["id"]),
                    f"demo-{int(fixture['case']['id'])}-desk-mark-{ticker}",
                    ticker=ticker,
                    as_of="2025-01-03",
                    spot=102.5,
                )
                for ticker in closing_engine.context.tickers
            }
        )
        economic = float(closing_engine.value(closing_trade)) - float(
            opening_engine.value(opening_trade)
        )
        desk = float(error_engine.value(closing_trade)) - float(
            opening_engine.value(opening_trade)
        )
        targets[closing_trade.trade_id] = desk
        explained[closing_trade.trade_id] = economic
    return reconciliation_metrics(targets, explained, tolerance=0.01)


def _endpoint(
    snapshot_id: str,
    timestamp: str,
    target: Portfolio,
    engine: PortfolioEngine,
) -> PnLEndpoint:
    """Build a Phase 3 endpoint while retaining the legacy engine path."""
    return PnLEndpoint(
        snapshot_id=snapshot_id,
        timestamp=timestamp,
        target=Portfolio.from_dict(target.to_dict()),
        engine=engine,
        market_snapshot_ids={
            ticker: engine.context.market(ticker).snapshot_id
            for ticker in engine.context.tickers
        },
        metadata={"source": "offline-fixture"},
    )


def _attribution_payload(
    run: PnLRun,
    fixture: dict[str, Any],
    settings: AttributionSettings,
) -> dict[str, Any]:
    """Adapt to endpoint-aware core APIs without duplicating pricing formulas."""
    parameters = signature(attribution_run).parameters
    common: dict[str, Any] = {
        "settings": settings,
    }
    if int(fixture["case"]["id"]) in (2, 3, 5):
        # Unchanged positions with an explicit closing IV on the trade.
        common["market_base"] = fixture["opening_portfolio"]
    if "endpoints" in parameters:
        try:
            opening = _endpoint(
                run.opening_snapshot_id,
                run.opening_timestamp,
                fixture["opening_portfolio"],
                fixture["opening_engine"],
            )
            closing = _endpoint(
                run.closing_snapshot_id,
                run.closing_timestamp,
                fixture["closing_portfolio"],
                fixture["closing_engine"],
            )
            desk_opening, desk_closing = _desk_values(fixture)
            extras = {}
            if "reference_events" in parameters:
                extras["reference_events"] = fixture["reference_events"]
            if "desk_opening_value" in parameters:
                extras["desk_opening_value"] = desk_opening
            if "desk_closing_value" in parameters:
                extras["desk_closing_value"] = desk_closing
            return attribution_run(
                run,
                fixture["opening_portfolio"],
                fixture["opening_engine"],
                _attribution_moves(int(fixture["case"]["id"])),
                fixture["submitted_events"],
                endpoints=PnLEndpoints(opening, closing),
                **common,
                **extras,
            )
        except TypeError as exc:
            if "mappingproxy" not in str(exc):
                raise
    if {"closing_target", "closing_engine"} <= parameters.keys():
        extras = {}
        if "reference_events" in parameters:
            extras["reference_events"] = fixture["reference_events"]
        desk_opening, desk_closing = _desk_values(fixture)
        if "desk_opening_value" in parameters:
            extras["desk_opening_value"] = desk_opening
        if "desk_closing_value" in parameters:
            extras["desk_closing_value"] = desk_closing
        return attribution_run(
            run,
            fixture["opening_portfolio"],
            fixture["opening_engine"],
            _attribution_moves(int(fixture["case"]["id"])),
            fixture["submitted_events"],
            closing_target=fixture["closing_portfolio"],
            closing_engine=fixture["closing_engine"],
            **common,
            **extras,
        )
    closing_value = float(
        fixture["closing_engine"].value(fixture["closing_portfolio"])
    )
    return attribution_run(
        run,
        fixture["opening_portfolio"],
        fixture["opening_engine"],
        _attribution_moves(int(fixture["case"]["id"])),
        fixture["submitted_events"],
        closing_value=closing_value,
        **common,
    )


def _serializable(value: Any) -> Any:
    if isinstance(value, pd.DataFrame):
        return [_serializable(item) for item in value.to_dict(orient="records")]
    if isinstance(value, Mapping):
        return {str(key): _serializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serializable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_serializable(item) for item in value), key=str)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def run_demo_case(case_id: int) -> dict[str, Any]:
    """Evaluate one independent fixture using real Phase 1/2 valuation."""
    fixture = _fixture(int(case_id))
    settings = AttributionSettings(
        method="shapley" if len(_moves(int(case_id))) > 1 else "sequential",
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
    manifest = _manifest(fixture["case"], fixture)
    payload = _attribution_payload(manifest, fixture, settings)
    desk_opening, desk_closing = _desk_values(fixture)
    if payload.get("desk_pnl") is None:
        payload["desk_pnl"] = (
            desk_closing
            - desk_opening
            + sum(
                event.amount
                for event in fixture["submitted_events"]
                if event.is_position_cash_flow
            )
        )
    contractual = contractual_cashflow_check(
        fixture["submitted_events"], fixture["reference_events"]
    )
    payload["contractual_cashflow_control"] = contractual
    payload.setdefault("cash_ledger", [
        __import__("dataclasses").asdict(item)
        for item in event_ledger(fixture["submitted_events"])
    ])
    payload.setdefault("reference_cash_ledger", [
        __import__("dataclasses").asdict(item)
        for item in event_ledger(fixture["reference_events"])
    ])
    payload["case_id"] = int(case_id)
    payload["case_name"] = fixture["case"]["name"]
    payload["demo_notice"] = "Synthetic frozen ARCHIVED fixtures; live market refresh disabled"
    payload["expected_findings_revealed"] = False
    payload["fixture"] = {
        "opening_snapshot_ids": [
            market.snapshot_id
            for market in (fixture["opening_engine"].context.market(ticker)
                            for ticker in fixture["opening_engine"].context.tickers)
        ],
        "closing_snapshot_ids": [
            market.snapshot_id
            for market in (fixture["closing_engine"].context.market(ticker)
                            for ticker in fixture["closing_engine"].context.tickers)
        ],
        "opening_trade_ids": [trade.trade_id for trade in fixture["opening_trades"]],
        "closing_trade_ids": [trade.trade_id for trade in fixture["closing_trades"]],
        "submitted_event_count": len(fixture["submitted_events"]),
        "reference_event_count": len(fixture["reference_events"]),
    }
    trade_reconciliation = _trade_reconciliation(fixture)
    if trade_reconciliation is not None:
        payload["trade_reconciliation"] = trade_reconciliation
    if int(case_id) == 18:
        stock_change = (
            fixture["closing_trades"][1].signed_quantity
            - fixture["opening_trades"][1].signed_quantity
        )
        funding = sum(
            event.amount
            for event in fixture["submitted_events"]
            if event.event_type in {"purchase", "sale"}
        )
        payload["self_financing"] = {
            "hedge_quantity_change": stock_change,
            "position_change_value": stock_change
            * fixture["closing_engine"].context.market("DEMO").spot,
            "ledger_funding": funding,
            "financing_error": (
                stock_change
                * fixture["closing_engine"].context.market("DEMO").spot
                + funding
            ),
        }
        opening_option = fixture["opening_trades"][0]
        closing_option = fixture["closing_trades"][0]
        opening_hedge = fixture["opening_trades"][1]
        closing_hedge = fixture["closing_trades"][1]
        option_pnl = (
            fixture["closing_engine"].value(closing_option)
            - fixture["opening_engine"].value(opening_option)
        )
        hedge_funding = sum(
            event.amount
            for event in fixture["submitted_events"]
            if event.trade_id == opening_hedge.trade_id
            and event.event_type in {"purchase", "sale"}
        )
        transaction_cost = sum(
            abs(event.amount)
            for event in fixture["submitted_events"]
            if event.trade_id == opening_hedge.trade_id
            and event.event_type == "fee"
        )
        hedge_pnl = (
            fixture["closing_engine"].value(closing_hedge)
            - fixture["opening_engine"].value(opening_hedge)
            + hedge_funding
        )
        payload["hedging"] = {
            "option_pnl": option_pnl,
            "hedge_pnl": hedge_pnl,
            "transaction_cost": transaction_cost,
            "net_pnl": option_pnl + hedge_pnl - transaction_cost,
            "financing_error": payload["self_financing"]["financing_error"],
        }
    exceptions = []
    for breach in contractual["breaches"]:
        exceptions.append(
            {
                "exception_id": f"phase3-demo-{case_id}-{breach['event_id']}",
                "run_id": manifest.run_id,
                "trade_id": next(
                    (
                        event.trade_id
                        for event in fixture["reference_events"]
                        if event.event_id == breach["event_id"]
                    ),
                    None,
                ),
                "category": "missing_or_unexpected_cashflow",
                "severity": "REVIEW",
                "status": "OPEN",
                "impact": breach["residual"],
                "evidence": breach,
                "recommended_investigation": (
                    "Compare submitted cash ledger to the independent contractual schedule."
                ),
            }
        )
    for control in payload["controls"]["controls"]:
        if control["status"] == "FAIL":
            exceptions.append(
                {
                    "exception_id": f"phase3-demo-{case_id}-{control['control']}",
                    "run_id": manifest.run_id,
                    "trade_id": None,
                    "category": f"{control['control']}_reconciliation",
                    "severity": "REVIEW",
                    "status": "OPEN",
                    "impact": control["residual"],
                    "evidence": control,
                    "recommended_investigation": (
                        "Investigate the independent control difference and supporting inputs."
                    ),
                }
            )
    for breach in payload["position_reconciliation"]["breaches"]:
        exceptions.append(
            {
                "exception_id": f"phase3-demo-{case_id}-position-{breach['trade_id']}",
                "run_id": manifest.run_id,
                "trade_id": breach["trade_id"],
                "category": "quantity_mismatch",
                "severity": "REVIEW",
                "status": "OPEN",
                "impact": breach["residual"],
                "evidence": breach,
                "recommended_investigation": (
                    "Reconcile opening quantity, signed transactions and closing holdings."
                ),
            }
        )
    if trade_reconciliation is not None:
        for breach in trade_reconciliation["breaches"]:
            exceptions.append(
                {
                    "exception_id": f"phase3-demo-{case_id}-{breach['trade_id']}",
                    "run_id": manifest.run_id,
                    "trade_id": breach["trade_id"],
                    "category": "trade_desk_difference",
                    "severity": "REVIEW",
                    "status": "OPEN",
                    "impact": breach["residual"],
                    "evidence": breach,
                    "recommended_investigation": (
                        "Compare submitted desk mark with independently valued trade P&L."
                    ),
                }
            )
    payload["exceptions"] = exceptions
    return _serializable(payload)


def run_all_demo() -> list[dict[str, Any]]:
    """Run all cases from fresh, independent fixture instances."""
    return [run_demo_case(case["id"]) for case in DEMO_CASES]
