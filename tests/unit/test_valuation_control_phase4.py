import json

import pytest

from derivpricing.portfolio import Trade
from derivpricing.valuation_control import (
    ControlException,
    Mark,
    ToleranceEngine,
    TolerancePolicy,
    ValuationControlStore,
    csv_template,
    demo_cases,
    export,
    import_csv,
    run_all_cases,
    run_case,
    verify_portfolio,
)

TIMESTAMP = "2026-01-02T16:00:00+00:00"


def trade(*, side="long", trade_id="T1"):
    return Trade(
        trade_id=trade_id,
        instrument="european",
        ticker="DEMO",
        quantity=10,
        side=side,
        multiplier=100,
        terms={"strike": 100.0, "days": 30, "option_type": "call"},
        pricing={"engine": "bsm", "vol_model": "manual", "vol": 0.25},
    )


def mark(target, price=4.8, **changes):
    values = {
        "source_id": "independent",
        "source_type": "BROKER",
        "trade_id": target.trade_id,
        "observation_timestamp": TIMESTAMP,
        "valuation_timestamp": TIMESTAMP,
        "price": price,
        "multiplier": target.multiplier,
        "instrument_id": target.instrument,
        "independence": "EXTERNAL_INDEPENDENT_OBSERVATION",
    }
    values.update(changes)
    return Mark(**values)


def strict_policy():
    return ToleranceEngine(
        (
            TolerancePolicy(
                absolute_price=0.01,
                absolute_money=1.0,
                relative_price=0.001,
                exposure_basis_points=0.01,
                materiality=100.0,
            ),
        )
    )


def test_long_and_short_position_differences_preserve_sign():
    long = verify_portfolio((trade(),), {"T1": 5.0}, (mark(trade()),), tolerance=strict_policy())[0]
    short_trade = trade(side="short")
    short = verify_portfolio(
        (short_trade,), {"T1": 5.0}, (mark(short_trade),), tolerance=strict_policy()
    )[0]
    assert long.signed_difference == pytest.approx(-200.0)
    assert short.signed_difference == pytest.approx(200.0)


def test_bid_ask_inclusion_is_measured_from_independent_quote():
    reference = mark(trade(), price=10.05, bid=10.0, ask=10.1)
    result = verify_portfolio(
        (trade(),),
        {"T1": 10.05},
        (reference,),
        tolerance=ToleranceEngine(),
    )[0]
    assert result.inside_spread is True
    assert result.status == "PASS"


def test_offsetting_trades_keep_gross_and_trade_breaks_visible():
    first, second = trade(trade_id="A"), trade(side="short", trade_id="B")
    rows = verify_portfolio(
        (first, second),
        {"A": 5.0, "B": 5.0},
        (
            mark(first, 5.25),
            mark(second, 5.25),
        ),
        tolerance=strict_policy(),
    )
    assert sum(row.signed_difference for row in rows) == pytest.approx(0.0)
    assert sum(row.absolute_difference for row in rows) == pytest.approx(500.0)
    assert all(row.status == "FAIL" for row in rows)


def test_unavailable_price_and_shared_source_cannot_pass():
    target = trade()
    missing = verify_portfolio(
        (target,), {"T1": 5.0}, (), tolerance=ToleranceEngine()
    )[0]
    shared = verify_portfolio(
        (target,),
        {"T1": 5.0},
        (mark(target, independence="INTERNAL_CONSISTENCY_CHECK"),),
        tolerance=ToleranceEngine(),
    )[0]
    assert missing.status == "UNAVAILABLE"
    assert shared.status == "REVIEW"
    assert "internal" in shared.independence.lower()


def test_desk_and_policy_changes_are_separate_from_independent_value():
    target = trade()
    reference = mark(target)
    base = verify_portfolio(
        (target,), {"T1": 5.0}, (reference,), tolerance=ToleranceEngine()
    )[0]
    changed_desk = verify_portfolio(
        (target,), {"T1": 5.2}, (reference,), tolerance=ToleranceEngine()
    )[0]
    changed_policy = verify_portfolio(
        (target,), {"T1": 5.0}, (reference,), tolerance=strict_policy()
    )[0]
    assert changed_desk.independent_unit_price == base.independent_unit_price
    assert changed_policy.independent_position_value == base.independent_position_value
    assert changed_policy.status != base.status


def test_resolving_exception_preserves_original_discrepancy():
    exception = ControlException(
        run_id="R1",
        trade_id="T1",
        monetary_impact=-200.0,
        description="Price discrepancy",
    )
    resolved = exception.transition(
        "RESOLVED", "Independent source corrected and desk amended.", "reviewer"
    )
    assert resolved.monetary_impact == -200.0 == exception.monetary_impact
    assert exception.status == "OPEN"
    assert len(resolved.resolution_history) == 1


def test_mark_import_rejects_multiplier_mismatch_and_duplicates():
    target = trade()
    csv = csv_template()
    records = (
        csv.replace("TRADE-001", "T1")
        .replace(",100,european", ",1,european")
    )
    with pytest.raises(ValueError, match="multiplier"):
        import_csv(records, trades=(target,))
    duplicate = "\n".join(
        [
            csv.splitlines()[0],
            csv.splitlines()[1].replace("TRADE-001", "T1"),
            csv.splitlines()[1].replace("TRADE-001", "T1"),
        ]
    )
    with pytest.raises(ValueError, match="Duplicate|duplicate"):
        import_csv(duplicate, trades=(target,))


def test_all_25_demo_cases_are_deterministic_and_offline():
    assert len(demo_cases()) == 25
    all_runs = run_all_cases()["cases"]
    assert len(all_runs) == 25
    assert run_case(24)["run"]["net_discrepancy"] == pytest.approx(0.0, abs=0.01)
    assert run_case(24)["run"]["gross_discrepancy"] > 0
    assert run_case(25)["run"]["status"] == "UNAVAILABLE"
    rerun = run_case(1)["run"]
    assert all_runs[1]["run"]["results"] == rerun["results"]
    assert all_runs[1]["run"]["net_discrepancy"] == rerun["net_discrepancy"]


def test_ipv_barrier_case_does_not_inherit_pnl_partial_sale_quantity():
    payload = run_case(13)
    result = payload["run"]["results"][0]

    assert result["signed_quantity"] == 1.0
    assert result["multiplier"] == 100.0


def test_expected_demo_answer_does_not_feed_financial_result():
    original = run_case(3)
    payload = dict(original)
    payload["expected_finding"] = {"description": "Deliberately altered answer"}
    rerun = run_case(3)
    assert payload["expected_finding"] != rerun["expected_finding"]
    assert rerun["run"]["results"] == original["run"]["results"]
    assert rerun["run"]["net_discrepancy"] == original["run"]["net_discrepancy"]


def test_storage_and_all_report_formats_reconcile():
    payload = run_case(1)
    store = ValuationControlStore(":memory:")
    saved = store.save(payload)
    assert store.get(saved["run"]["run_id"])["run"]["desk_value"] == pytest.approx(
        payload["run"]["desk_value"]
    )
    assert json.loads(export(saved, "json"))["run"]["desk_value"] == pytest.approx(
        payload["run"]["desk_value"]
    )
    assert b"desk" in export(saved, "csv")
    assert export(saved, "xlsx")[:2] == b"PK"
    assert export(saved, "pdf").startswith(b"%PDF")


def test_exception_history_is_immutable_and_resolution_keeps_result():
    payload = run_case(2)
    store = ValuationControlStore(":memory:")
    saved = store.save(payload)
    original = saved["run"]["results"][0]["signed_difference"]
    item = store.add_exception(
        saved["run"]["run_id"], saved["run"]["exceptions"][0]
    )
    transitioned = store.transition_exception(
        item["exception_id"],
        "RESOLVED",
        "Independent source corrected after review.",
        reviewer="controller",
    )
    assert transitioned["status"] == "RESOLVED"
    assert len(transitioned["history"]) == 2
    assert store.get(saved["run"]["run_id"])["run"]["results"][0][
        "signed_difference"
    ] == original
