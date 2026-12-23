"""Offline Phase 2B cross-module consistency and reproducible baseline."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import platform
import statistics
import tracemalloc
from dataclasses import asdict
from inspect import signature
from math import exp
from time import perf_counter
from typing import Any, Callable

import numpy as np
import pandas as pd
import scipy

from derivpricing.analytics.implied_vol import HestonModel, volEngine
from derivpricing.marketdata.snapshot import MarketSnapshot
from derivpricing.pnl import AttributionSettings, PnLEngine, PnLRun
from derivpricing.pnl.attribution import shapley_attribution
from derivpricing.pnl.reports import run_json as pnl_run_json
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade
from derivpricing.portfolio.registry import build_instrument
from derivpricing.risk.greeks import portfolio_greeks
from derivpricing.risk.scenarios import MarketScenario, run_scenario
from derivpricing.validation.volatility.implied_volatility import (
    brent_implied_volatility,
    independent_bsm_price,
)
from derivpricing.valuation_control import ToleranceEngine
from derivpricing.valuation_control.independent_pricing import model_mark, verify_trade
from derivpricing.valuation_control.reporting import run_json as ipv_run_json

ROOT = os.path.dirname(os.path.abspath(__file__))
AS_OF = "2025-01-02"
SEED = 20260215
PRICE_TOLERANCE = 1e-10
GREEK_TOLERANCE = 5e-5


def _archive_payload() -> dict[str, Any]:
    """One immutable source used to reconstruct every archive snapshot."""
    return {
        "archive_id": "phase2b-frozen-offline-v1",
        "as_of": AS_OF,
        "markets": {
            "ALPHA": {
                "ticker": "ALPHA",
                "spot": 100.0,
                "dividend_yield": 0.01,
                "rate_curve": {"1M": 0.03, "1Y": 0.03},
                "volatility": 0.24,
            },
            "BETA": {
                "ticker": "BETA",
                "spot": 112.5,
                "dividend_yield": 0.012,
                "rate_curve": {"1M": 0.03, "1Y": 0.03},
                "volatility": 0.26,
            },
        },
        "seed": SEED,
        "data_source": "deterministic-synthetic-offline",
        "network_calls": 0,
    }


def _load_archive_payload() -> dict[str, Any]:
    path = os.path.join(ROOT, "frozen_archive.json")
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def _option_chain(ticker: str, as_of: str) -> pd.DataFrame:
    rows = []
    for days in (30, 90, 180, 365):
        for strike_ratio, option_type in ((0.9, "put"), (1.0, "call"), (1.1, "call")):
            strike = 100.0 * strike_ratio
            if ticker == "BETA":
                strike *= 1.125
            rows.append(
                {
                    "days": days,
                    "strike": strike,
                    "mid": 2.5 + days / 365.0,
                    "bid": 2.4 + days / 365.0,
                    "ask": 2.6 + days / 365.0,
                    "option_type": option_type,
                    "expiry": pd.Timestamp(as_of) + pd.Timedelta(days=days),
                    "contract_symbol": (
                        f"{ticker}{pd.Timestamp(as_of).date():%y%m%d}"
                        f"{option_type[0].upper()}{strike:.0f}"
                    ),
                    "volume": 100,
                    "openInterest": 500,
                    "lastTradeDate": pd.Timestamp(f"{as_of}T15:59:00Z"),
                }
            )
    return pd.DataFrame(rows)


def restore_market(payload: dict[str, Any], ticker: str) -> MarketSnapshot:
    values = payload["markets"][ticker]
    return MarketSnapshot(
        ticker,
        spot=values["spot"],
        option_chain=_option_chain(ticker, payload["as_of"]),
        rate_curve=values["rate_curve"],
        dividend_yield=values["dividend_yield"],
        as_of=payload["as_of"],
        mode="ARCHIVED",
        snapshot_id=f"{payload['archive_id']}:{ticker}",
        valuation_timestamp=f"{payload['as_of']}T21:00:00+00:00",
        source_timestamps={
            "spot": f"{payload['as_of']}T21:00:00+00:00",
            "option_chain": f"{payload['as_of']}T21:00:00+00:00",
            "rates": f"{payload['as_of']}T21:00:00+00:00",
            "dividend_yield": payload["as_of"],
        },
        data_sources={
            "spot": payload["data_source"],
            "option_chain": payload["data_source"],
            "rates": payload["data_source"],
            "dividend_yield": payload["data_source"],
        },
    )


def frozen_markets(payload: dict[str, Any]) -> dict[str, MarketSnapshot]:
    return {
        ticker: restore_market(payload, ticker)
        for ticker in payload["markets"]
    }


def representative_trades() -> tuple[Trade, ...]:
    common = {
        "vol_model": "manual",
        "rate": 0.03,
        "dividend_yield": 0.01,
        "seed": SEED,
    }
    return (
        Trade(
            "x-european",
            "european",
            "ALPHA",
            quantity=2,
            multiplier=100.0,
            terms={"strike": 100.0, "days": 90, "option_type": "call"},
            pricing={**common, "engine": "bsm", "vol": 0.24},
        ),
        Trade(
            "x-american",
            "american",
            "ALPHA",
            quantity=1.5,
            side="short",
            multiplier=100.0,
            terms={"strike": 100.0, "days": 90, "option_type": "put"},
            pricing={**common, "engine": "binomial", "vol": 0.24, "steps": 240},
        ),
        Trade(
            "x-digital",
            "digital",
            "ALPHA",
            quantity=3,
            multiplier=100.0,
            terms={
                "strike": 100.0,
                "days": 90,
                "option_type": "call",
                "payout_type": "cash",
                "payout": 1.0,
            },
            pricing={**common, "engine": "bsm", "vol": 0.24},
        ),
        Trade(
            "x-asian",
            "asian",
            "ALPHA",
            quantity=2,
            multiplier=100.0,
            terms={
                "strike": 100.0,
                "days": 90,
                "option_type": "call",
                "average": "geometric",
                "fixing_days": (30, 60, 90),
            },
            pricing={**common, "vol": 0.24, "paths": 4096},
        ),
        Trade(
            "x-barrier",
            "barrier",
            "ALPHA",
            quantity=1,
            multiplier=100.0,
            terms={
                "strike": 100.0,
                "days": 90,
                "option_type": "call",
                "barrier": 80.0,
                "barrier_type": "down_out",
            },
            pricing={**common, "engine": "analytic", "vol": 0.24},
        ),
        Trade(
            "x-lookback",
            "lookback",
            "ALPHA",
            quantity=1,
            multiplier=100.0,
            terms={
                "strike": 100.0,
                "days": 90,
                "option_type": "call",
                "historical_extreme": None,
            },
            pricing={**common, "engine": "analytic", "vol": 0.24},
        ),
        Trade(
            "x-basket",
            "basket",
            tickers=("ALPHA", "BETA"),
            quantity=1,
            multiplier=100.0,
            terms={
                "strike": 106.25,
                "days": 90,
                "option_type": "call",
                "weights": (0.5, 0.5),
                "average": "geometric",
            },
            pricing={
                **common,
                "vols": (0.24, 0.26),
                "dividend_yield": (0.01, 0.012),
                "correlation": [[1.0, 0.35], [0.35, 1.0]],
                "paths": 4096,
            },
        ),
        Trade(
            "x-variance",
            "variance_swap",
            "ALPHA",
            quantity=1,
            terms={
                "strike_vol": 0.25,
                "days": 365,
                "observations": 252,
                "notional": 1.0,
                "annualization": 252.0,
            },
            pricing={**common, "engine": "fair_variance", "vol": 0.24},
        ),
        Trade(
            "x-autocall",
            "autocallable",
            tickers=("ALPHA", "BETA"),
            quantity=1,
            terms={
                "initial_spots": (100.0, 112.5),
                "observation_days": (91, 182, 365),
                "coupon": 0.01,
                "coupon_barrier": 0.8,
                "call_barrier": (1.0, 1.0),
                "knock_in": 0.6,
                "memory": True,
                "notional": 1000.0,
                "monitoring": "observation",
            },
            pricing={
                **common,
                "vols": (0.24, 0.26),
                "dividend_yield": (0.01, 0.012),
                "correlation": [[1.0, 0.35], [0.35, 1.0]],
                "paths": 8192,
            },
        ),
        Trade(
            "x-convertible",
            "convertible",
            "ALPHA",
            quantity=2,
            terms={
                "face": 100.0,
                "days": 365,
                "coupon_rate": 0.02,
                "conversion_ratio": 1.0,
                "frequency": 2,
            },
            pricing={
                **common,
                "vol": 0.24,
                "spread": 0.025,
                "steps": 160,
            },
        ),
    )


def direct_adapter_value(
    trade: Trade, engine: PortfolioEngine
) -> tuple[float, dict[str, Any]]:
    instrument = build_instrument(trade)
    pricing = dict(trade.pricing)
    for key in ("overrides", "numerical", "manual"):
        pricing.update(pricing.pop(key, {}))
    parameters = signature(instrument.price_from_market).parameters
    pricing = (
        pricing
        if any(item.kind.name == "VAR_KEYWORD" for item in parameters.values())
        else {key: value for key, value in pricing.items() if key in parameters}
    )
    context = engine.context
    if trade.instrument in {"basket", "autocallable"}:
        markets = [context.market(ticker) for ticker in trade.tickers]
        if "vol" in pricing and "vols" not in pricing:
            pricing["vols"] = pricing.pop("vol")
        result = instrument.price_from_market(markets, **pricing)
    else:
        result = instrument.price_from_market(
            market=context.market(trade.tickers[0]), **pricing
        )
    unit = float(result.price) if hasattr(result, "price") else float(result)
    return unit, {
        "result_type": type(result).__name__,
        "snapshot_ids": [
            context.market(ticker).snapshot_id for ticker in trade.tickers
        ],
    }


def _position_scale(trade: Trade) -> float:
    return trade.signed_quantity * trade.multiplier


def direct_greeks(
    trade: Trade, engine: PortfolioEngine
) -> dict[str, Any] | None:
    if trade.instrument not in {
        "european",
        "american",
        "digital",
        "asian",
        "barrier",
        "lookback",
        "basket",
        "variance_swap",
        "autocallable",
        "convertible",
    }:
        return None
    instrument = build_instrument(trade)
    method = getattr(instrument, "greeks_from_market", None)
    if method is None:
        return None
    pricing = dict(trade.pricing)
    parameters = signature(method).parameters
    pricing = (
        pricing
        if any(item.kind.name == "VAR_KEYWORD" for item in parameters.values())
        else {key: value for key, value in pricing.items() if key in parameters}
    )
    if trade.instrument in {"basket", "autocallable"}:
        markets = [engine.context.market(ticker) for ticker in trade.tickers]
        return method(markets=markets, **pricing)
    return method(market=engine.context.market(trade.tickers[0]), **pricing)


def _greek_comparison(
    trade: Trade, direct: dict[str, Any] | None, risk: dict[str, Any]
) -> tuple[bool, str]:
    if direct is None:
        return True, "risk-only"
    direct_delta = direct.get("delta")
    risk_delta = risk.get("delta")
    if isinstance(direct_delta, (list, tuple, np.ndarray)):
        direct_delta = float(sum(abs(value) for value in np.asarray(direct_delta)))
        if isinstance(risk_delta, dict):
            risk_delta = float(sum(abs(value) for value in risk_delta.values()))
            direct_delta *= abs(_position_scale(trade))
            risk_delta = abs(risk_delta)
        if abs(direct_delta - risk_delta) > GREEK_TOLERANCE * max(1.0, direct_delta):
            return False, f"delta {direct_delta:.12g} != {risk_delta:.12g}"
        return True, "vector delta"
    scale = _position_scale(trade)
    expected = float(direct_delta) * scale
    actual = float(risk_delta)
    if abs(expected - actual) > GREEK_TOLERANCE * max(1.0, abs(expected)):
        return False, f"delta {expected:.12g} != {actual:.12g}"
    return True, "delta"


def _pnl_result(
    portfolio: Portfolio, engine: PortfolioEngine
) -> dict[str, Any]:
    run = PnLRun(
        opening_snapshot_id="phase2b-open",
        closing_snapshot_id="phase2b-close",
        opening_timestamp=f"{AS_OF}T21:00:00+00:00",
        closing_timestamp=f"{AS_OF}T21:00:00+00:00",
        seed=SEED,
        methodology="shapley",
    )
    return PnLEngine.run(
        run,
        portfolio,
        portfolio,
        engine,
        engine,
        moves={"spot": {ticker: 0.0 for ticker in engine.context.tickers}},
        settings=AttributionSettings(
            method="shapley",
            factor_order=("spot", "vol", "rate"),
            shapley_budget=8,
            seed=SEED,
        ),
    )


def cross_module_rows(
    markets: dict[str, MarketSnapshot], trades: tuple[Trade, ...]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    correlation = {("ALPHA", "BETA"): [[1.0, 0.35], [0.35, 1.0]]}
    engine = PortfolioEngine(
        markets=markets, as_of=AS_OF, correlations=correlation
    )
    portfolio = Portfolio("phase2b-representative", trades=list(trades))
    valuation = engine.valuation(portfolio)
    rows = []
    for trade in trades:
        direct_unit, direct_meta = direct_adapter_value(trade, engine)
        portfolio_unit = engine.valuation(trade).positions[0].unit_value
        portfolio_position = engine.value(trade)
        direct_position = direct_unit * _position_scale(trade)
        price_difference = portfolio_unit - direct_unit
        value_difference = portfolio_position - direct_position
        direct_risk = direct_greeks(trade, engine)
        risk = portfolio_greeks(trade, engine, higher_order=False)
        greek_match, greek_detail = _greek_comparison(trade, direct_risk, risk)
        mark = model_mark(
            engine,
            trade,
            source_id="phase2b-portfolio-engine",
            valuation_timestamp=f"{AS_OF}T21:00:00+00:00",
        )
        ipv = verify_trade(
            trade,
            direct_unit,
            (mark,),
            tolerance=ToleranceEngine(),
            portfolio_id=portfolio.portfolio_id,
        )
        resolved = {
            ticker: engine.context.market(ticker).resolved_market_inputs
            for ticker in trade.tickers
        }
        consistent = (
            abs(price_difference) <= PRICE_TOLERANCE
            and abs(value_difference) <= PRICE_TOLERANCE
            and greek_match
            and ipv.status == "PASS"
        )
        economic_consistent = (
            abs(price_difference) <= PRICE_TOLERANCE
            and abs(value_difference) <= PRICE_TOLERANCE
            and ipv.status == "PASS"
        )
        rows.append(
            {
                "instrument": trade.instrument,
                "trade_id": trade.trade_id,
                "tickers": "|".join(trade.tickers),
                "snapshot_ids": "|".join(direct_meta["snapshot_ids"]),
                "terms_sha256": hashlib.sha256(
                    json.dumps(trade.to_dict(), sort_keys=True).encode()
                ).hexdigest(),
                "quantity": trade.quantity,
                "side": trade.side,
                "signed_quantity": trade.signed_quantity,
                "multiplier": trade.multiplier,
                "currency": trade.currency,
                "spot": json.dumps(
                    [markets[ticker].spot for ticker in trade.tickers]
                ),
                "rate": 0.03,
                "dividend_yield": json.dumps(
                    [markets[ticker].get_dividend_yield(365) for ticker in trade.tickers]
                ),
                "volatility": json.dumps(
                    [trade.pricing.get("vols", trade.pricing.get("vol"))]
                ),
                "seed": SEED,
                "direct_unit_price": direct_unit,
                "portfolio_unit_price": portfolio_unit,
                "unit_price_difference": price_difference,
                "direct_position_value": direct_position,
                "portfolio_position_value": portfolio_position,
                "position_value_difference": value_difference,
                "direct_greeks": json.dumps(direct_risk, sort_keys=True),
                "risk_greeks": json.dumps(risk, sort_keys=True),
                "greek_consistent": greek_match,
                "greek_comparison": greek_detail,
                "resolved_market_inputs": json.dumps(resolved, default=str, sort_keys=True),
                "ipv_unit_price": ipv.independent_unit_price,
                "ipv_position_difference": ipv.signed_difference,
                "ipv_status": ipv.status,
                "risk_protocol": (
                    "portfolio: 5-point spot at relative 0.1%, "
                    "vol/rate finite difference 1e-4; direct: product-specific"
                ),
                "status": (
                    "PASS"
                    if consistent
                    else "REVIEW"
                    if economic_consistent
                    else "FAIL"
                ),
                "price_tolerance": PRICE_TOLERANCE,
                "greek_relative_tolerance": GREEK_TOLERANCE,
            }
        )
    pnl = _pnl_result(portfolio, engine)
    pnl_values = {
        row["trade_id"]: row["market_value"]
        for row in pnl["trade_rows"]
        if row["snapshot_id"] == "phase2b-close"
    }
    for row in rows:
        row["pnl_closing_value"] = pnl_values.get(row["trade_id"])
        row["pnl_vs_portfolio_difference"] = (
            row["pnl_closing_value"] - row["portfolio_position_value"]
            if row["pnl_closing_value"] is not None
            else None
        )
        if row["pnl_vs_portfolio_difference"] is not None and abs(
            row["pnl_vs_portfolio_difference"]
        ) > PRICE_TOLERANCE:
            row["status"] = "FAIL"
    details = {
        "portfolio_total": valuation.total,
        "pnl_result": pnl,
        "engine": engine,
        "portfolio": portfolio,
    }
    return rows, details


def _csv(path: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    fields = list(rows[0])
    with open(path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _benchmark(
    name: str,
    function: Callable[[], Any],
    *,
    dimensions: str,
    repetitions: int = 5,
    cache: str = "warm",
    network: str = "offline",
    paths: int | None = None,
    steps: int | None = None,
    memory: bool = True,
) -> dict[str, Any]:
    function()
    samples = []
    result = None
    for _ in range(repetitions):
        started = perf_counter()
        result = function()
        samples.append((perf_counter() - started) * 1000.0)
    peak = None
    if memory:
        tracemalloc.start()
        result = function()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    try:
        result_size = len(result) if hasattr(result, "__len__") else 1
    except TypeError:
        result_size = 1
    return {
        "operation": name,
        "status": "MEASURED",
        "median_ms": statistics.median(samples),
        "p95_ms": float(np.percentile(samples, 95)),
        "minimum_ms": min(samples),
        "maximum_ms": max(samples),
        "repetitions": repetitions,
        "peak_traced_bytes": peak,
        "input_dimensions": dimensions,
        "paths": paths,
        "steps": steps,
        "cache_status": cache,
        "network_class": network,
        "network_latency_included": False,
        "seed": SEED,
        "result_type": type(result).__name__,
        "result_size": result_size,
    }


def _synthetic_vol_engine() -> volEngine:
    engine = volEngine.__new__(volEngine)
    engine.ticker = "PHASE2B"
    engine.spot = 100.0
    heston = HestonModel(
        v0=0.04, kappa=2.0, theta=0.04, xi=0.3, rho=-0.5
    )
    rows = []
    for days in (30, 90, 180):
        t = days / 365.0
        rate = 0.03
        dividend = 0.01
        forward = 100.0 * exp((rate - dividend) * t)
        for log_moneyness in (-0.2, -0.1, -0.05, 0.0, 0.05, 0.1, 0.2):
            strike = forward * exp(log_moneyness)
            option_type = "call" if log_moneyness >= 0 else "put"
            price = heston.call(100.0, strike, days, rate, dividend)
            if option_type == "put":
                price += strike * exp(-rate * t) - 100.0 * exp(-dividend * t)
            iv = brent_implied_volatility(
                100.0,
                strike,
                t,
                max(price, 1e-8),
                rate=0.03,
                dividend_yield=0.01,
                option_type=option_type,
            )
            rows.append(
                {
                    "days": days,
                    "strike": strike,
                    "forward": forward,
                    "log_moneyness": log_moneyness,
                    "option_type": option_type,
                    "years_act365": t,
                    "rate_cc": rate,
                    "dividend_yield": dividend,
                    "mid": price,
                    "bid": price * 0.99,
                    "ask": price * 1.01,
                    "iv_mid": iv,
                    "total_variance": iv * iv * t,
                }
            )
    engine.vols_df = pd.DataFrame(rows)
    return engine


def performance_rows(
    archive: dict[str, Any],
    engine: PortfolioEngine,
    portfolio: Portfolio,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    trades = tuple(portfolio.trades)
    by_id = {trade.trade_id: trade for trade in trades}
    direct_by_id = {
        trade.trade_id: direct_adapter_value(trade, engine)[0] for trade in trades
    }
    heston_seed = {
        "v0": 0.04,
        "kappa": 2.0,
        "theta": 0.04,
        "xi": 0.3,
        "rho": -0.5,
    }
    svi_engine = _synthetic_vol_engine()
    svi_engine.calibrate_svi()
    pnl_payload = _pnl_result(portfolio, engine)
    marks = [
        model_mark(
            engine,
            trade,
            valuation_timestamp=f"{AS_OF}T21:00:00+00:00",
        )
        for trade in trades
    ]
    tolerance = ToleranceEngine()
    ipv_results = [
        verify_trade(trade, direct_by_id[trade.trade_id], marks, tolerance=tolerance)
        for trade in trades
    ]
    rows = [
        _benchmark(
            "snapshot_load_cold_archive",
            lambda: frozen_markets(archive),
            dimensions="2 markets; 12 option rows each",
            cache="cold",
        ),
        _benchmark(
            "snapshot_load_cached_context",
            lambda: [engine.context.market(ticker) for ticker in engine.context.tickers],
            dimensions="2 preloaded markets",
            cache="hot",
            repetitions=20,
            memory=False,
        ),
        _benchmark(
            "iv_inversion_option_chain",
            lambda: [
                brent_implied_volatility(
                    100.0,
                    strike,
                    90.0 / 365.0,
                    independent_bsm_price(
                        100.0, strike, 90.0 / 365.0, 0.24, 0.03, 0.01, "call"
                    ),
                    rate=0.03,
                    dividend_yield=0.01,
                )
                for strike in np.linspace(80.0, 120.0, 41)
            ],
            dimensions="41 strikes x 90-day maturity",
            repetitions=5,
        ),
        _benchmark(
            "svi_calibration",
            lambda: _synthetic_vol_engine().calibrate_svi(),
            dimensions="3 maturities x 7 strikes",
            repetitions=3,
            cache="cold_model",
        ),
        _benchmark(
            "heston_calibration",
            lambda: _synthetic_vol_engine().calibrate_heston(start=heston_seed),
            dimensions="3 maturities x 7 strikes; 5 parameters",
            repetitions=3,
            cache="cold_model",
        ),
        _benchmark(
            "dupire_grid_generation",
            lambda: [
                svi_engine.dupire_vol(float(strike), float(day))
                for day in (30, 60, 90, 120, 150)
                for strike in np.linspace(80.0, 120.0, 9)
            ],
            dimensions="5 maturities x 9 strikes",
            repetitions=3,
        ),
        _benchmark(
            "european_price",
            lambda: direct_adapter_value(by_id["x-european"], engine)[0],
            dimensions="1 trade; BSM",
            repetitions=20,
        ),
        _benchmark(
            "american_price",
            lambda: direct_adapter_value(by_id["x-american"], engine)[0],
            dimensions="1 trade; binomial",
            steps=240,
            repetitions=7,
        ),
        _benchmark(
            "asian_price",
            lambda: direct_adapter_value(by_id["x-asian"], engine)[0],
            dimensions="1 trade; 3 fixings",
            paths=4096,
            steps=3,
        ),
        _benchmark(
            "barrier_price",
            lambda: direct_adapter_value(by_id["x-barrier"], engine)[0],
            dimensions="1 trade; analytical continuous barrier",
            repetitions=20,
        ),
        _benchmark(
            "lookback_price",
            lambda: direct_adapter_value(by_id["x-lookback"], engine)[0],
            dimensions="1 trade; analytical continuous lookback",
            repetitions=20,
        ),
        _benchmark(
            "basket_price",
            lambda: direct_adapter_value(by_id["x-basket"], engine)[0],
            dimensions="1 trade; 2 assets",
            paths=4096,
            repetitions=7,
        ),
        _benchmark(
            "autocallable_price",
            lambda: direct_adapter_value(by_id["x-autocall"], engine)[0],
            dimensions="1 trade; 2 assets; 3 observations",
            paths=8192,
            steps=3,
            repetitions=5,
        ),
        _benchmark(
            "convertible_price",
            lambda: direct_adapter_value(by_id["x-convertible"], engine)[0],
            dimensions="1 bond; 1 underlying; semiannual coupons",
            steps=160,
            repetitions=5,
        ),
        _benchmark(
            "variance_swap_price",
            lambda: direct_adapter_value(by_id["x-variance"], engine)[0],
            dimensions="1 swap; 252 observations",
            repetitions=20,
        ),
        _benchmark(
            "portfolio_valuation",
            lambda: engine.value(portfolio),
            dimensions="10 derivative trades; 2 markets",
            paths=12288,
            repetitions=3,
        ),
        _benchmark(
            "portfolio_greeks",
            lambda: portfolio_greeks(portfolio, engine, higher_order=False),
            dimensions="10 trades; 2 markets; delta/gamma/vega/rho/dividend",
            paths=12288,
            repetitions=3,
        ),
        _benchmark(
            "stress_testing",
            lambda: run_scenario(
                portfolio,
                engine,
                MarketScenario(
                    name="phase2b-stress",
                    spot={"ALPHA": -0.05, "BETA": -0.08},
                    vol={"ALPHA": 0.03, "BETA": 0.03},
                    rate=0.01,
                    dividend_yield=0.002,
                ),
            ),
            dimensions="10 trades; 4 factor classes; 2 markets",
            paths=12288,
            repetitions=3,
        ),
        _benchmark(
            "pnl_attribution",
            lambda: _pnl_result(portfolio, engine),
            dimensions="10 trades; identical opening/closing markets",
            paths=12288,
            repetitions=2,
        ),
        _benchmark(
            "shapley_attribution",
            lambda: shapley_attribution(
                portfolio,
                engine,
                {
                    "spot": {"ALPHA": 0.01, "BETA": -0.01},
                    "vol": {"ALPHA": 0.01, "BETA": 0.01},
                    "rate": 0.001,
                },
                ("spot", "vol", "rate"),
                budget=16,
                seed=SEED,
            ),
            dimensions="10 trades; 3 factors; 16 permutations",
            paths=12288,
            repetitions=3,
        ),
        _benchmark(
            "ipv_verification",
            lambda: [
                verify_trade(
                    trade,
                    direct_by_id[trade.trade_id],
                    marks,
                    tolerance=tolerance,
                )
                for trade in trades
            ],
            dimensions="10 trades x 1 internal model mark",
            paths=12288,
            repetitions=3,
        ),
        _benchmark(
            "pnl_report_json",
            lambda: pnl_run_json(pnl_payload),
            dimensions=f"{len(pnl_payload['trade_rows'])} trade endpoint rows",
            repetitions=10,
            memory=False,
        ),
        _benchmark(
            "ipv_report_json",
            lambda: ipv_run_json({"run": {"results": [asdict(item) for item in ipv_results]}}),
            dimensions="10 IPV results",
            repetitions=10,
            memory=False,
        ),
    ]
    python = platform.python_implementation() + " " + platform.python_version()
    environment = {
        "python": python,
        "python_executable": os.sys.executable,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": (
            os.environ.get("PROCESSOR_IDENTIFIER")
            or platform.processor()
            or "unknown"
        ),
        "logical_cpu_count": os.cpu_count(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "scipy": scipy.__version__,
    }
    for row in rows:
        row.update(
            {
                "environment_sha256": hashlib.sha256(
                    json.dumps(environment, sort_keys=True).encode()
                ).hexdigest(),
                "cpu": environment["processor"],
                "logical_cpu_count": environment["logical_cpu_count"],
                "python": environment["python"],
                "python_executable": environment["python_executable"],
                "platform": environment["platform"],
                "numpy_version": environment["numpy"],
                "pandas_version": environment["pandas"],
                "scipy_version": environment["scipy"],
                "seed": SEED,
            }
        )
    return rows, environment


def main() -> None:
    os.makedirs(ROOT, exist_ok=True)
    archive = _archive_payload()
    with open(
        os.path.join(ROOT, "frozen_archive.json"), "w", encoding="utf-8"
    ) as stream:
        json.dump(archive, stream, indent=2, sort_keys=True)
    persisted = _load_archive_payload()
    markets = frozen_markets(persisted)
    trades = representative_trades()
    with open(
        os.path.join(ROOT, "frozen_representative_trades.json"),
        "w",
        encoding="utf-8",
    ) as stream:
        json.dump([trade.to_dict() for trade in trades], stream, indent=2, sort_keys=True)
    consistency, details = cross_module_rows(markets, trades)
    performance, environment = performance_rows(
        persisted, details["engine"], details["portfolio"]
    )
    _csv(os.path.join(ROOT, "14_CROSS_MODULE_CONSISTENCY.csv"), consistency)
    _csv(os.path.join(ROOT, "15_PERFORMANCE_BASELINE.csv"), performance)
    with open(
        os.path.join(ROOT, "phase2b_environment.json"), "w", encoding="utf-8"
    ) as stream:
        json.dump(environment, stream, indent=2, sort_keys=True)
    summary = {
        "archive_id": persisted["archive_id"],
        "seed": SEED,
        "network_calls": 0,
        "instrument_count": len(consistency),
        "consistency_pass": sum(row["status"] == "PASS" for row in consistency),
        "consistency_review": sum(row["status"] == "REVIEW" for row in consistency),
        "consistency_fail": sum(row["status"] == "FAIL" for row in consistency),
        "discrepancies": [
            {
                "instrument": row["instrument"],
                "unit_price_difference": row["unit_price_difference"],
                "position_value_difference": row["position_value_difference"],
                "greek_comparison": row["greek_comparison"],
                "pnl_vs_portfolio_difference": row["pnl_vs_portfolio_difference"],
                "ipv_status": row["ipv_status"],
            }
            for row in consistency
            if row["status"] != "PASS"
        ],
        "performance_operations": len(performance),
    }
    with open(
        os.path.join(ROOT, "phase2b_summary.json"), "w", encoding="utf-8"
    ) as stream:
        json.dump(summary, stream, indent=2, sort_keys=True)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
