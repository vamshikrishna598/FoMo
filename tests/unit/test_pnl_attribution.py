import json
from zipfile import ZipFile

import pytest

from derivpricing.pnl import (
    AttributionSettings,
    CashEvent,
    PnLRun,
    cash_view_pnl,
    position_view_pnl,
    reconciliation_metrics,
    shapley_attribution,
)
from derivpricing.pnl.demo import (
    demo_cases,
    reveal_case,
    run_all_demo,
    run_demo_case,
)
from derivpricing.pnl.reports import run_csv, run_excel, run_json, run_pdf
from derivpricing.pnl.storage import PnLRunStore
from derivpricing.portfolio import Portfolio, PortfolioEngine, Trade


class Market:
    ticker = "ABC"
    spot = 100.0
    data_sources = {"spot": "test"}
    resolved_market_inputs = {}

    def get_rate(self, days):
        return 0.03

    def get_rate_with_source(self, days):
        return self.get_rate(days), "test"

    def get_dividend_yield(self, days):
        return 0.01

    def get_dividend_yield_with_source(self, days):
        return self.get_dividend_yield(days), "test"

    def get_iv(self, *args, **kwargs):
        return 0.2


def european():
    return Portfolio(trades=[
        Trade(
            "pnl-option",
            "european",
            "ABC",
            terms={"strike": 100.0, "days": 30, "option_type": "call"},
            pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.2},
        )
    ])


def test_position_and_nav_accounting_for_partial_sale():
    events = (
        CashEvent("sale", "sale", "2025-01-02", amount=4120.0, quantity=-40.0),
        CashEvent("fee", "fee", "2025-01-02", amount=-2.0),
    )
    assert position_view_pnl(10_000.0, 6_300.0, events) == pytest.approx(418.0)
    assert cash_view_pnl(10_000.0, 10_418.0, events=()) == pytest.approx(418.0)


def test_cash_only_external_deposit_is_zero_investment_pnl():
    events = (
        CashEvent("deposit", "deposit", "2025-01-02", amount=500.0),
    )
    assert cash_view_pnl(1000.0, 1500.0, events) == 0.0


def test_coupon_and_missing_coupon_are_explicit():
    submitted = ()
    reference = (CashEvent("coupon", "coupon", "2025-01-03", amount=5.0),)
    assert position_view_pnl(100.0, 95.0, submitted) == -5.0
    assert position_view_pnl(100.0, 95.0, reference) == 0.0


def test_duplicate_event_ids_are_rejected():
    from derivpricing.pnl import event_ledger

    with pytest.raises(ValueError, match="Duplicate"):
        event_ledger([
            CashEvent("x", "fee", "2025-01-02", amount=-1.0),
            CashEvent("x", "fee", "2025-01-03", amount=-1.0),
        ])


def test_shapley_is_reproducible_and_efficient():
    portfolio = european()
    engine = PortfolioEngine(markets={"ABC": Market()})
    moves = {"spot": 1.0, "vol": 0.02, "rate": 0.001}
    first = shapley_attribution(
        portfolio, engine, moves, ("spot", "vol", "rate"), budget=100, seed=7
    )
    second = shapley_attribution(
        portfolio, engine, moves, ("spot", "vol", "rate"), budget=100, seed=7
    )
    assert first == second
    assert first["efficiency_error"] == pytest.approx(0.0, abs=1e-10)


def test_reconciliation_keeps_offsetting_trade_errors_visible():
    result = reconciliation_metrics(
        {"a": 10.0, "b": -10.0},
        {"a": 7.5, "b": -7.5},
    )
    assert result["net_residual"] == 0.0
    assert result["absolute_residual"] == 5.0
    assert len(result["breaches"]) == 2


def test_all_eighteen_demo_cases_run_offline():
    results = run_all_demo()
    assert len(results) == len(demo_cases()) == 18
    assert all(item["run"]["demo"] for item in results)
    assert all(item["run"]["market_sources"]["all"].startswith("synthetic") for item in results)
    assert all(item["arithmetic_closure_error"] == pytest.approx(0.0) for item in results)
    assert all(
        item["economic_pnl"]
        == pytest.approx(item["closing_value"] - item["opening_value"] + item["cash_flows"])
        for item in results
    )
    assert all("expected_findings" not in item for item in results)
    assert all(item["expected_findings_revealed"] is False for item in results)
    assert results == run_all_demo()


def test_each_demo_case_keeps_findings_in_reveal_only():
    assert {item["id"] for item in demo_cases()} == set(range(1, 19))
    for case in demo_cases():
        payload = run_demo_case(case["id"])
        revealed = reveal_case(case["id"])
        assert payload["case_id"] == revealed["case_id"] == case["id"]
        assert payload["run"]["run_id"] == f"phase3-demo-{case['id']:02d}"
        assert revealed["expected_findings"]
        assert revealed["raw_inputs"]["opening_trades"]
        assert revealed["raw_inputs"]["closing_trades"]
        json.dumps(revealed, allow_nan=False)
        assert "raw_inputs" not in payload
        assert "expected_findings" not in payload


def test_unchanged_demo_control_has_zero_pnl():
    result = run_demo_case(16)
    assert result["economic_pnl"] == pytest.approx(0.0)
    assert result["economic_unexplained"] == pytest.approx(0.0)


def test_demo_lifecycle_and_credit_cases_are_economically_nonzero():
    barrier = run_demo_case(7)
    credit = run_demo_case(9)
    assert barrier["economic_pnl"] < 0
    assert abs(credit["economic_pnl"]) > 0
    assert "lifecycle" in barrier["case_name"].lower() or barrier["case_id"] == 7


def test_basket_correlation_demo_has_nonzero_repricing():
    result = run_demo_case(6)
    assert abs(result["economic_pnl"]) > 1e-8


def test_model_and_omitted_cash_failures_are_isolated():
    model = run_demo_case(14)
    assert model["economic_pnl"] != pytest.approx(0.0)
    assert model["lifecycle_pnl"] == pytest.approx(model["economic_pnl"])

    missing_coupon = run_demo_case(15)
    control = missing_coupon["contractual_cashflow_control"]
    assert control["status"] == "FAIL"
    assert control["gross_residual"] == pytest.approx(5.0)
    assert control["net_residual"] == pytest.approx(-5.0)
    assert missing_coupon["cash_flows"] == pytest.approx(0.0)


def test_offsetting_trade_faults_remain_visible():
    result = run_demo_case(17)["trade_reconciliation"]
    assert result["net_residual"] == pytest.approx(0.0)
    assert result["gross_residual"] == pytest.approx(5.0)
    assert len(result["breaches"]) == 2


def test_delta_hedge_rebalance_is_computed_and_self_financing():
    result = run_demo_case(18)
    hedge = result["self_financing"]
    assert hedge["hedge_quantity_change"] != pytest.approx(0.0)
    assert hedge["position_change_value"] == pytest.approx(
        -hedge["ledger_funding"]
    )
    assert hedge["financing_error"] == pytest.approx(0.0)
    assert any(
        event["event_type"] == "fee" and event["amount"] != 0.0
        for event in result["cash_ledger"]
    )
    valuation = result["hedging"]
    assert valuation["transaction_cost"] == pytest.approx(0.05)
    assert valuation["financing_error"] == pytest.approx(0.0)
    assert valuation["net_pnl"] == pytest.approx(
        valuation["option_pnl"]
        + valuation["hedge_pnl"]
        - valuation["transaction_cost"]
    )


def test_run_store_and_reports_reconcile():
    payload = run_demo_case(1)
    store = PnLRunStore(":memory:")
    store.save(payload)
    loaded = store.get(payload["run"]["run_id"])
    assert loaded["economic_pnl"] == payload["economic_pnl"]
    assert json.loads(run_json(loaded))["economic_pnl"] == payload["economic_pnl"]
    assert b"economic_pnl" in run_csv(loaded)
    assert run_pdf(loaded).startswith(b"%PDF")
    with ZipFile(__import__("io").BytesIO(run_excel(loaded))) as workbook:
        assert "xl/workbook.xml" in workbook.namelist()


def test_run_manifest_rejects_unknown_currency():
    with pytest.raises(ValueError, match="USD"):
        PnLRun("open", "close", "a", "b", currency="EUR")


def test_settings_reject_unsupported_attribution():
    with pytest.raises(ValueError, match="method"):
        AttributionSettings(method="invented")
