"""Application service for the portfolio Valuation Control workstation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from derivpricing.portfolio import PortfolioEngine
from derivpricing.valuation_control import (
    Mark,
    ToleranceEngine,
    ValuationControlService,
    ValuationControlStore,
    bid_offer_adjustment,
    csv_template,
    demo_cases,
    import_csv,
    import_json,
    json_template,
    run_all_cases,
    run_case,
    tolerance_template,
    validate_trade,
)
from fomo_ui.state import DATA_DIR

DEFAULT_DATABASE = DATA_DIR / "fomo_valuation_control.sqlite3"


class ValuationControlDeskService:
    def __init__(self, portfolios: Any, store: ValuationControlStore | None = None) -> None:
        self.portfolios = portfolios
        self.store = store or ValuationControlStore(DEFAULT_DATABASE)

    def _engine(self) -> PortfolioEngine:
        def factory(ticker: str) -> Any:
            value = self.portfolios.market_factory(ticker)
            return value[0] if isinstance(value, tuple) else value

        if self.portfolios.market_factory is None:
            return PortfolioEngine()
        return PortfolioEngine(market_factory=factory)

    def run(
        self,
        portfolio_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        portfolio = self.portfolios.get_portfolio(portfolio_id)
        engine = self._engine().freeze(portfolio)
        desk_marks = payload.get("desk_marks") or {}
        if not desk_marks:
            desk_marks = {
                trade.trade_id: float(engine.value(trade))
                for trade in portfolio.open_trades
            }
        records = payload.get("marks") or ()
        supplied_marks: tuple[Mark, ...]
        if isinstance(records, str):
            supplied_marks = import_json(records, trades=portfolio.open_trades)
        else:
            from derivpricing.valuation_control import parse_marks

            supplied_marks = parse_marks(records, trades=portfolio.open_trades)
        desk_imports = tuple(
            mark for mark in supplied_marks if mark.source_type.value == "TRADING_DESK"
        )
        if desk_imports:
            desk_marks = {
                **dict(desk_marks),
                **{mark.trade_id: mark.unit_price for mark in desk_imports},
            }
        marks = tuple(
            mark for mark in supplied_marks if mark.source_type.value != "TRADING_DESK"
        )
        policies = payload.get("tolerance_policies")
        tolerance = (
            ValuationControlService.tolerance_policies(policies)
            if policies
            else ToleranceEngine()
        )
        result = ValuationControlService(engine, tolerance=tolerance).run(
            portfolio,
            desk_marks,
            marks,
            valuation_timestamp=payload.get("valuation_timestamp"),
            market_evidence=payload.get("market_evidence"),
            metadata={
                "desk_mark_source": (
                    "manual/imported"
                    if payload.get("desk_marks")
                    else "portfolio engine recreation"
                ),
                "independent_mark_count": len(marks),
                "mode": "portfolio",
            },
        )
        return self._enrich(result)

    @staticmethod
    def _enrich(payload: dict[str, Any]) -> dict[str, Any]:
        run = payload.get("run", {})
        adjustments = []
        for row in run.get("results", ()):
            references = row.get("raw_marks", ())
            if references:
                mark = references[0]
                if mark.get("bid") is not None and mark.get("ask") is not None:
                    from derivpricing.portfolio import Trade

                    trade = Trade.from_dict(
                        {
                            "trade_id": row["trade_id"],
                            "instrument": row["instrument"],
                            "quantity": abs(row["signed_quantity"]),
                            "side": "long" if row["signed_quantity"] > 0 else "short",
                            "multiplier": row["multiplier"],
                            "currency": row["currency"],
                        }
                    )
                    adjustments.append(
                        bid_offer_adjustment(
                            trade,
                            mark["bid"],
                            mark["ask"],
                            reference_price=mark.get("mid") or mark.get("price"),
                        )
                    )
        run["adjustments"] = adjustments
        run["verified_coverage_by_count"] = (
            run.get("verified_count", 0) / max(len(run.get("results", ())), 1)
        )
        gross_desk = sum(
            abs(float(item.get("desk_position_value") or 0.0))
            for item in run.get("results", ())
        )
        run["verified_coverage_by_value"] = (
            float(run.get("verified_value") or 0.0) / gross_desk
            if gross_desk
            else None
        )
        run["material_exceptions"] = sum(
            item.get("monetary_impact") not in ("", None)
            and abs(float(item.get("monetary_impact") or 0.0)) >= 5000
            for item in run.get("exceptions", ())
        )
        return payload

    def validate_trade(self, portfolio_id: str, trade_id: str) -> dict[str, Any]:
        portfolio = self.portfolios.get_portfolio(portfolio_id)
        trade = portfolio.get_trade(trade_id)
        return {"trade_id": trade_id, "results": validate_trade(trade)}

    def cases(self) -> list[dict[str, Any]]:
        return [dict(item) for item in demo_cases()]

    def run_demo(self, case_id: int, *, reveal: bool = False) -> dict[str, Any]:
        result = run_case(case_id)
        if not reveal:
            result.pop("expected_finding", None)
            result.pop("raw_inputs", None)
        return self._enrich(result)

    def run_all_demo(self) -> dict[str, Any]:
        payload = run_all_cases()
        cases = []
        for case_id, result in payload["cases"].items():
            result.pop("expected_finding", None)
            result.pop("raw_inputs", None)
            cases.append(self._enrich(result))
        return {**payload, "cases": cases}

    def import_marks(
        self, portfolio_id: str, content: bytes, import_format: str
    ) -> list[dict[str, Any]]:
        portfolio = self.portfolios.get_portfolio(portfolio_id)
        marks = (
            import_csv(content, trades=portfolio.open_trades)
            if import_format.lower() == "csv"
            else import_json(content, trades=portfolio.open_trades)
        )
        from derivpricing.portfolio.serialization import json_safe

        return json_safe(marks)

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        saved = self.store.save(payload)
        run = saved["run"]
        for exception in run.get("exceptions", ()):
            self.store.add_exception(run["run_id"], dict(exception))
        return saved

    def exceptions(self, run_id: str) -> list[dict[str, Any]]:
        return self.store.list_exceptions(run_id)

    def transition_exception(
        self, exception_id: str, status: str, justification: str, reviewer: str
    ) -> dict[str, Any]:
        return self.store.transition_exception(
            exception_id, status, justification, reviewer=reviewer
        )

    def save_corrected(
        self, parent_run_id: str, payload: dict[str, Any], reason: str
    ) -> dict[str, Any]:
        saved = self.store.save_corrected(parent_run_id, payload, reason=reason)
        for exception in saved["run"].get("exceptions", ()):
            corrected = dict(exception)
            corrected["parent_exception_id"] = exception.get("exception_id")
            corrected["exception_id"] = uuid4().hex
            self.store.add_exception(saved["run"]["run_id"], corrected)
        return saved

    def get(self, run_id: str) -> dict[str, Any]:
        return self.store.get(run_id)

    def history(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.store.list(limit)

    @staticmethod
    def templates(kind: str) -> tuple[str, str]:
        if kind == "desk":
            return csv_template("TRADING_DESK"), "text/csv"
        if kind == "broker":
            return csv_template("BROKER"), "text/csv"
        if kind == "vendor":
            return csv_template("VENDOR"), "text/csv"
        if kind == "json":
            return json_template(), "application/json"
        if kind == "tolerance":
            return tolerance_template(), "text/csv"
        raise ValueError("template must be desk, broker, vendor, json or tolerance")
