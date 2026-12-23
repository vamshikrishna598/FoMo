import csv
import io
import json
from copy import deepcopy
from zipfile import ZipFile

import pytest

from derivpricing.pnl import (
    CashEvent,
    PnLRunStore,
    contractual_cashflow_check,
    desk_control,
    independent_controls,
)
from derivpricing.pnl.demo import run_demo_case
from derivpricing.pnl.reports import run_csv, run_excel, run_json, run_pdf


def test_independent_controls_use_persisted_fields_and_allow_fault_injection():
    payload = {
        "opening_value": 100.0,
        "closing_value": 110.0,
        "cash_flows": 2.0,
        "economic_pnl": 12.0,
        "explained_pnl": 11.5,
        "economic_residual": 0.5,
        "endpoint_reconstruction_error": 0.0,
    }
    result = independent_controls(payload)
    assert result["status"] == "FAIL"
    assert result["failures"] == ["economic"]
    assert result["unavailable"] == ["desk"]
    assert desk_control(payload)["status"] == "UNAVAILABLE"

    faulty = independent_controls(
        payload,
        calculators={"position": lambda *_args, **_kwargs: {
            "control": "position",
            "residual": 99.0,
            "gross_residual": 99.0,
            "status": "FAIL",
        }},
    )
    assert faulty["failures"] == ["position", "economic"]
    assert faulty["gross_residual"] == pytest.approx(99.5)


def test_independent_controls_are_defensive_for_generic_payloads():
    missing = independent_controls({"economic_unexplained": 2.5, "desk_pnl": None})
    assert missing["unavailable"] == ["position", "economic", "desk", "endpoint"]
    assert missing["net_residual"] == 0.0
    aliased = {
        "opening_value": 0,
        "closing_value": 5,
        "cash_flows": 0,
        "economic_pnl": 5,
        "explained_pnl": 4,
        "economic_unexplained": 1,
        "endpoint_reconstruction_error": 0,
    }
    assert independent_controls(aliased)["failures"] == ["economic"]
    with pytest.raises(ValueError, match="finite"):
        independent_controls(aliased, tolerance=float("nan"))


def test_contractual_cashflow_check_preserves_gross_and_net_errors():
    submitted = (
        CashEvent("coupon-1", "coupon", "2025-01-01", amount=10.0),
        CashEvent("fee-1", "fee", "2025-01-01", amount=-1.0),
    )
    contractual = (
        CashEvent("coupon-1", "coupon", "2025-01-01", amount=9.0),
        CashEvent("fee-1", "fee", "2025-01-01", amount=1.0),
    )
    result = contractual_cashflow_check(
        submitted, contractual, clock=lambda: "2025-01-02T00:00:00Z"
    )
    assert result["net_residual"] == pytest.approx(-1.0)
    assert result["gross_residual"] == pytest.approx(3.0)
    assert result["checked_at"] == "2025-01-02T00:00:00Z"
    assert result["status"] == "FAIL"


def test_exception_transitions_are_justified_and_history_is_append_only():
    store = PnLRunStore(":memory:")
    payload = run_demo_case(1)
    store.save(payload)
    run_id = payload["run"]["run_id"]
    store.add_exception("ex-1", run_id, "trade-1", {"status": "OPEN"})
    store.transition_exception("ex-1", "UNDER_REVIEW", "", reviewer="reviewer")
    with pytest.raises(ValueError, match="justification"):
        store.transition_exception(
            "ex-1", "ACCEPTED_WITH_EXPLANATION", "", reviewer="reviewer"
        )
    exception = store.transition_exception(
        "ex-1",
        "ACCEPTED_WITH_EXPLANATION",
        "Timing difference confirmed by contract",
        reviewer="reviewer",
    )
    assert [item["status"] for item in exception["history"]] == [
        "OPEN",
        "UNDER_REVIEW",
        "ACCEPTED_WITH_EXPLANATION",
    ]
    assert store.audit_payload(run_id)["exceptions"][0]["history"] == exception["history"]


def test_rerun_is_linked_without_replacing_the_parent():
    payload = run_demo_case(1)
    store = PnLRunStore(":memory:")
    store.save(payload)
    rerun = deepcopy(payload)
    rerun["run"]["run_id"] = "rerun-1"
    rerun["run"]["created_at"] = "2099-01-01T00:00:00+00:00"
    store.save_rerun(payload["run"]["run_id"], rerun, reason="Corrected cashflow")
    parent = store.get(payload["run"]["run_id"])
    linked = store.get("rerun-1")
    assert parent["run"].get("parent_run_id") is None
    assert linked["run"]["parent_run_id"] == payload["run"]["run_id"]
    assert store.rerun_parent("rerun-1")["reason"] == "Corrected cashflow"
    with pytest.raises(ValueError, match="already exists"):
        store.save(parent)


def test_all_reports_include_phase3_sections_and_csv_neutralizes_formulas():
    payload = run_demo_case(1)
    payload["trades"][0]["trade_id"] = "=HYPERLINK(\"bad\")"
    payload["exceptions"] = [
        {
            "exception_id": "+exception",
            "status": "OPEN",
            "trade_id": "trade",
            "justification": "@formula",
        }
    ]
    rows = list(csv.reader(io.StringIO(run_csv(payload).decode())))
    text = "\n".join(",".join(row) for row in rows)
    assert "'=HYPERLINK" in text
    assert "'+exception" in text
    assert "Revaluations" in text
    assert b"TRADES" in run_pdf(payload)
    with ZipFile(io.BytesIO(run_excel(payload))) as workbook:
        names = workbook.namelist()
        assert "xl/worksheets/sheet4.xml" in names
        assert "xl/worksheets/sheet7.xml" in names
        workbook_xml = b"".join(workbook.read(name) for name in names if "sheet" in name)
        assert b"'=HYPERLINK" in workbook_xml


def test_store_is_an_immutable_snapshot_and_exception_identity_is_fixed():
    source = {
        "run": {
            "run_id": "run-a",
            "portfolio_id": "portfolio",
            "created_at": "2025-01-01T00:00:00Z",
        },
        "economic_pnl": 1.0,
    }
    other = deepcopy(source)
    other["run"]["run_id"] = "run-b"
    store = PnLRunStore(":memory:")
    saved = store.save(source)
    source["economic_pnl"] = 99.0
    saved["economic_pnl"] = 98.0
    assert store.get("run-a")["economic_pnl"] == 1.0
    store.save(other)
    store.add_exception("exception-a", "run-a", None, {"status": "OPEN"})
    with pytest.raises(ValueError, match="different run or trade"):
        store.add_exception("exception-a", "run-b", None, {"status": "OPEN"})
    with pytest.raises(Exception, match="immutable"):
        store._connection.execute(
            "UPDATE pnl_runs SET manifest='{}' WHERE run_id='run-a'"
        )


def test_reports_are_complete_and_json_is_machine_readable():
    payload = {
        "run": {"run_id": "complete", "market_sources": {"desk": "archive"}},
        "events": [{"event_id": "=1", "event_type": "coupon", "amount": 1}],
        "trades": [{"trade_id": "T1", "instrument": "option"}],
        "positions": [{"trade_id": "T1", "signed_quantity": 2}],
        "factors": [{"name": "spot"}],
        "intermediate": {"sequential": {"estimate": 1}},
        "controls": {
            "controls": [{"control": "desk", "status": "UNAVAILABLE"}],
            "status": "PASS_WITH_UNAVAILABLE",
            "net_residual": 0,
            "gross_residual": 0,
        },
        "cashflow_reconciliation": {
            "rows": [{"event_id": "coupon", "status": "PASS"}],
            "net_residual": 0,
            "gross_residual": 0,
        },
        "exceptions": [{"exception_id": "E1", "status": "OPEN"}],
        "economic_pnl": 1,
    }
    assert json.loads(run_json(payload))["run"]["market_sources"]["desk"] == "archive"
    csv_text = run_csv(payload).decode()
    for section in (
        "Events",
        "Trades",
        "Positions",
        "Intermediate",
        "Controls",
        "Cashflow Reconciliation",
        "Exceptions",
    ):
        assert section in csv_text
    assert "PDF" in run_pdf(payload).decode("latin-1", "ignore")[:20]
    with ZipFile(io.BytesIO(run_excel(payload))) as workbook:
        assert "xl/worksheets/sheet12.xml" in workbook.namelist()
