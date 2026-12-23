"""P&L Attribution application service."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from hashlib import sha256
from time import perf_counter
from typing import Any
from uuid import uuid4

from derivpricing.pnl import (
    AttributionSettings,
    PnLRun,
    PnLRunStore,
    run_endpoints,
)
from derivpricing.pnl.demo import demo_cases, reveal_case, run_demo_case
from derivpricing.portfolio import Portfolio, PortfolioEngine
from derivpricing.risk.scenarios import MarketScenario, shocked_engine
from fomo_ui.state import DATA_DIR

from .portfolio_service import PortfolioService
from .volatility.archive import SnapshotArchive

DEFAULT_DATABASE = DATA_DIR / "fomo_pnl.sqlite3"
DEFAULT_MARKET_ARCHIVE = (
    DATA_DIR / "market_snapshot_archive.sqlite3"
)


class PnLService:
    def __init__(
        self,
        portfolios: PortfolioService,
        store: PnLRunStore | None = None,
    ) -> None:
        self.portfolios = portfolios
        self.store = store or PnLRunStore(DEFAULT_DATABASE)
        self.archive = SnapshotArchive(DEFAULT_MARKET_ARCHIVE)

    def cases(self) -> list[dict[str, Any]]:
        return demo_cases()

    def run_demo(self, case_id: int, *, reveal: bool = False) -> dict[str, Any]:
        started = perf_counter()
        payload = run_demo_case(case_id)
        payload["run"] = {
            **payload["run"],
            "run_id": uuid4().hex,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        payload["performance"] = {
            "retrieval_ms": 0.0,
            "valuation_ms": 0.0,
            "attribution_ms": (perf_counter() - started) * 1000.0,
            "export_ms": 0.0,
        }
        if reveal:
            revealed = reveal_case(case_id)
            payload["expected_findings"] = revealed["expected_findings"]
            payload["raw_inputs"] = revealed["raw_inputs"]
            payload["expected_findings_revealed"] = True
        return payload

    def run_all_demo(self) -> list[dict[str, Any]]:
        return [self.run_demo(case["id"]) for case in demo_cases()]

    def run(self, portfolio_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        started = perf_counter()
        mode = str(payload.get("mode", "scenario")).upper()
        if mode not in {"HISTORICAL", "SCENARIO"}:
            raise ValueError("mode must be HISTORICAL or SCENARIO")
        scenario_records = {}
        market_base = None
        moves = dict(payload.get("moves") or {})
        opening_id = str(payload.get("opening_snapshot_id") or "scenario-open")
        closing_id = str(payload.get("closing_snapshot_id") or "scenario-close")
        if opening_id == closing_id:
            raise ValueError("Opening and closing snapshot IDs must differ")

        if mode == "HISTORICAL":
            opening_ids = dict(
                payload.get("opening_snapshot_ids")
                or payload.get("opening_market_snapshots")
                or {}
            )
            closing_ids = dict(
                payload.get("closing_snapshot_ids")
                or payload.get("closing_market_snapshots")
                or {}
            )
            if not opening_ids or not closing_ids:
                raise ValueError(
                    "Historical P&L requires independent opening and closing "
                    "archived snapshot-ID maps."
                )
            if "opening_portfolio" not in payload or "closing_portfolio" not in payload:
                raise ValueError(
                    "Historical P&L requires independent opening and closing "
                    "position snapshots."
                )
            opening = Portfolio.from_dict(payload["opening_portfolio"])
            closing = Portfolio.from_dict(payload["closing_portfolio"])
            opening_markets = {
                ticker: self.archive.restore_snapshot(int(snapshot_id))
                for ticker, snapshot_id in opening_ids.items()
            }
            closing_markets = {
                ticker: self.archive.restore_snapshot(int(snapshot_id))
                for ticker, snapshot_id in closing_ids.items()
            }
            opening_engine = PortfolioEngine(markets=opening_markets).freeze(opening)
            closing_engine = PortfolioEngine(markets=closing_markets).freeze(closing)
        else:
            opening = self.portfolios.get_portfolio(portfolio_id)

            def factory(ticker: str) -> Any:
                market = (
                    self.portfolios.market_factory(ticker)
                    if self.portfolios.market_factory
                    else None
                )
                if market is None:
                    from derivpricing.marketdata.snapshot import MarketSnapshot

                    market = MarketSnapshot(ticker)
                market = market[0] if isinstance(market, tuple) else market
                if getattr(market, "mode", None) == "LIVE":
                    record = self.archive.archive_snapshot(market)
                    scenario_records[ticker] = record
                    market = self.archive.restore_snapshot(record)
                return market

            opening_engine = PortfolioEngine(market_factory=factory).freeze(opening)
            if payload.get("closing_portfolio"):
                closing = Portfolio.from_dict(payload["closing_portfolio"])
            else:
                closing = opening
            scenario = MarketScenario(
                name="pnl-scenario",
                spot=moves.get("spot", 0.0),
                vol=moves.get("vol", 0.0),
                rate=moves.get("rate", 0.0),
                dividend_yield=moves.get("dividend_yield", 0.0),
                credit=moves.get("credit", 0.0),
                correlation=moves.get("correlation"),
                time=moves.get("time", 0.0),
                relative={"spot": False, "vol": False},
            )
            # Preserve rolled contract terms without applying market overrides twice.
            market_base = closing
            if scenario.time:
                _, market_base = shocked_engine(
                    closing, opening_engine, MarketScenario(name="roll", time=scenario.time)
                )
            closing_engine, closing = shocked_engine(
                closing, opening_engine, scenario
            )
            closing_engine.freeze(closing)

        if scenario_records:
            payload = {**payload, "scenario_archive_ids": scenario_records}
        base_date = None
        if mode == "SCENARIO":
            for symbol in opening_engine.context.tickers:
                base_date = getattr(opening_engine.context.market(symbol), "as_of", None)
                if base_date is not None:
                    break
        retrieval_ms = (perf_counter() - started) * 1000.0
        portfolio = opening
        market_sources = {}
        for label, endpoint_engine in (
            ("opening", opening_engine), ("closing", closing_engine)
        ):
            for ticker in endpoint_engine.context.tickers:
                market_sources[f"{label}.{ticker}"] = dict(
                    getattr(endpoint_engine.context.market(ticker), "data_sources", {})
                    or {}
                )
        run_input = {
            "portfolio_id": portfolio_id,
            "mode": mode,
            "opening_snapshot_id": opening_id,
            "closing_snapshot_id": closing_id,
            "moves": moves,
            "scenario_archive_ids": scenario_records,
            "events": payload.get("events", ()),
        }
        manifest = PnLRun(
            opening_snapshot_id=opening_id,
            closing_snapshot_id=closing_id,
            opening_timestamp=str(
                payload.get("opening_timestamp")
                or opening_engine.context.as_of
                or base_date
                or (
                    datetime.now(timezone.utc).isoformat()
                    if mode == "SCENARIO"
                    else "unavailable"
                )
            ),
            closing_timestamp=str(
                payload.get("closing_timestamp")
                or closing_engine.context.as_of
                or base_date
                or (
                    datetime.now(timezone.utc).isoformat()
                    if mode == "SCENARIO"
                    else "unavailable"
                )
            ),
            portfolio_id=portfolio_id,
            trade_ids=tuple(trade.trade_id for trade in portfolio.trades),
            methodology=str(payload.get("method", "sequential")),
            market_sources=market_sources,
            seed=int(payload.get("seed", 42)),
            settings={**payload, "mode": mode},
            input_hash=sha256(
                json.dumps(run_input, sort_keys=True, default=str).encode()
            ).hexdigest(),
            demo=False,
        )
        attribution_started = perf_counter()
        result = run_endpoints(
            manifest,
            opening,
            closing,
            opening_engine,
            closing_engine,
            payload.get("events", ()),
            opening_snapshot_id=opening_id,
            closing_snapshot_id=closing_id,
            market_base=market_base,
            opening_timestamp=manifest.opening_timestamp,
            closing_timestamp=manifest.closing_timestamp,
            moves=(
                {key: value for key, value in moves.items() if key != "time"}
                if mode == "SCENARIO"
                else moves
            ),
            settings=AttributionSettings(
                method=str(payload.get("method", "sequential")),
                greek_mode=str(payload.get("greek_mode", "extended")),
                factor_order=tuple(
                    payload.get(
                        "factor_order",
                        ("time", "spot", "rate", "dividend_yield", "vol"),
                    )
                ),
                surface_convention=str(
                    payload.get("surface_convention", "sticky_strike")
                ),
                materiality=float(payload.get("materiality", 0.01)),
                seed=int(payload.get("seed", 42)),
            ),
            desk_opening_value=payload.get("desk_opening_value"),
            desk_closing_value=payload.get("desk_closing_value"),
            reference_events=payload.get("reference_events"),
        )
        result["performance"] = {
            "retrieval_ms": retrieval_ms,
            "valuation_ms": 0.0,
            "attribution_ms": (perf_counter() - attribution_started) * 1000.0,
            "total_ms": (perf_counter() - started) * 1000.0,
            "export_ms": 0.0,
        }
        result["run"]["mode"] = mode
        if scenario_records:
            result["run"]["settings"] = {**result["run"]["settings"],
                                         "scenario_archive_ids": scenario_records}
        return result

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        stored = self.store.save(payload)
        for item in payload.get("exceptions", ()):
            exception = dict(item)
            exception["exception_id"] = (
                f"{stored['run']['run_id']}:{item.get('exception_id')}"
            )
            self.store.add_exception(
                str(exception["exception_id"]),
                stored["run"]["run_id"],
                item.get("trade_id"),
                exception,
                note=str(item.get("recommended_investigation") or ""),
            )
        return stored

    def save_rerun(
        self, parent_run_id: str, payload: dict[str, Any], reason: str
    ) -> dict[str, Any]:
        stored = self.store.save_rerun(parent_run_id, payload, reason=reason)
        for item in payload.get("exceptions", ()):
            exception = dict(item)
            exception["exception_id"] = (
                f"{stored['run']['run_id']}:{item.get('exception_id')}"
            )
            self.store.add_exception(
                str(exception["exception_id"]),
                stored["run"]["run_id"],
                item.get("trade_id"),
                exception,
                note=str(item.get("recommended_investigation") or ""),
            )
        return stored

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.list(limit)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self.store.get(run_id)

    def exceptions(self, run_id: str) -> list[dict[str, Any]]:
        return self.store.list_exceptions(run_id)

    def transition_exception(
        self,
        exception_id: str,
        status: str,
        justification: str,
        reviewer: str,
    ) -> dict[str, Any]:
        return self.store.transition_exception(
            exception_id,
            status,
            justification,
            reviewer=reviewer,
        )
