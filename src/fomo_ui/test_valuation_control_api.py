from fastapi.testclient import TestClient

from .app import app, valuation_control_service

client = TestClient(app)


class OfflineMarket:
    ticker = "DEMO"
    spot = 100.0
    source_timestamps = {}
    data_quality_warnings = ()
    discount_curve = object()
    dividend_curve = object()

    def get_rate(self, days):
        return 0.03

    def get_rate_with_source(self, days):
        return 0.03, "offline"

    def get_dividend_yield(self, days):
        return 0.0

    def get_dividend_yield_with_source(self, days):
        return 0.0, "offline"

    def get_iv(self, *args, **kwargs):
        return 0.25


def _use_offline_market(monkeypatch):
    monkeypatch.setattr(
        valuation_control_service.portfolios,
        "market_factory",
        lambda ticker: OfflineMarket(),
    )


def test_demo_configuration_and_reveal_are_separate():
    cases = client.get("/api/valuation-control/demo/cases")
    assert cases.status_code == 200
    assert len(cases.json()["cases"]) == 25
    hidden = client.post("/api/valuation-control/demo/3").json()
    revealed = client.post("/api/valuation-control/demo/3?reveal=true").json()
    assert "expected_finding" not in hidden
    assert "expected_finding" in revealed
    assert hidden["run"]["results"] == revealed["run"]["results"]


def test_all_demo_cases_run_through_api():
    response = client.post("/api/valuation-control/demo/run-all")
    assert response.status_code == 200
    payload = response.json()
    assert payload["case_count"] == len(payload["cases"]) == 25
    assert payload["cases"][-1]["run"]["status"] == "UNAVAILABLE"
    assert payload["offline"] is True


def test_mark_templates_and_malformed_import_are_explicit():
    template = client.get("/api/valuation-control/templates/broker")
    assert template.status_code == 200
    assert "source_id" in template.text
    portfolio = client.post(
        "/api/portfolios",
        json={
            "name": "IPV import test",
            "trades": [
                {
                    "trade_id": "IPV-T1",
                    "instrument": "european",
                    "ticker": "DEMO",
                    "quantity": 1,
                    "multiplier": 100,
                    "terms": {
                        "strike": 100,
                        "days": 30,
                        "option_type": "call",
                    },
                    "pricing": {
                        "engine": "bsm",
                        "vol_model": "manual",
                        "vol": 0.25,
                    },
                }
            ],
        },
    ).json()
    bad = client.post(
        f"/api/valuation-control/portfolios/{portfolio['portfolio_id']}/marks/import",
        content=b"source_id\nbroken",
    )
    assert bad.status_code == 422
    assert "missing columns" in bad.text


def test_save_get_history_and_export_control_run():
    payload = client.post("/api/valuation-control/demo/1").json()
    saved = client.post("/api/valuation-control/runs", json=payload)
    assert saved.status_code == 201
    run_id = saved.json()["run"]["run_id"]
    assert client.get(f"/api/valuation-control/runs/{run_id}").status_code == 200
    assert any(
        item["run"]["run_id"] == run_id
        for item in client.get("/api/valuation-control/runs").json()["runs"]
    )
    for output in ("json", "csv", "xlsx", "pdf"):
        response = client.get(
            f"/api/valuation-control/runs/{run_id}/export?format={output}"
        )
        assert response.status_code == 200
        assert response.content
    exceptions = client.get(
        f"/api/valuation-control/runs/{run_id}/exceptions"
    ).json()["exceptions"]
    assert isinstance(exceptions, list)


def test_exception_transition_requires_justification():
    payload = client.post("/api/valuation-control/demo/2").json()
    saved = client.post("/api/valuation-control/runs", json=payload).json()
    exception = client.get(
        f"/api/valuation-control/runs/{saved['run']['run_id']}/exceptions"
    ).json()["exceptions"][0]
    rejected = client.post(
        f"/api/valuation-control/exceptions/{exception['exception_id']}/transition",
        json={"status": "RESOLVED", "justification": ""},
    )
    assert rejected.status_code == 422
    accepted = client.post(
        f"/api/valuation-control/exceptions/{exception['exception_id']}/transition",
        json={
            "status": "RESOLVED",
            "justification": "Corrected stale spot source after investigation.",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "RESOLVED"


def test_corrected_valuation_is_new_linked_run():
    original = client.post("/api/valuation-control/demo/3").json()
    saved = client.post("/api/valuation-control/runs", json=original).json()
    corrected = client.post("/api/valuation-control/demo/1").json()
    response = client.post(
        f"/api/valuation-control/runs/{saved['run']['run_id']}/corrected",
        params={"reason": "Desk mark amended after investigation"},
        json=corrected,
    )
    assert response.status_code == 201
    assert response.json()["run"]["run_id"] != saved["run"]["run_id"]


def test_portfolio_without_independent_marks_is_unavailable_not_pass(monkeypatch):
    _use_offline_market(monkeypatch)
    portfolio = client.post(
        "/api/portfolios",
        json={
            "name": "IPV unavailable test",
            "trades": [
                {
                    "trade_id": "IPV-T2",
                    "instrument": "european",
                    "ticker": "DEMO",
                    "quantity": 1,
                    "multiplier": 100,
                    "terms": {
                        "strike": 100,
                        "days": 30,
                        "option_type": "call",
                    },
                    "pricing": {
                        "engine": "bsm",
                        "vol_model": "manual",
                        "vol": 0.25,
                    },
                }
            ],
        },
    ).json()
    response = client.post(
        f"/api/valuation-control/portfolios/{portfolio['portfolio_id']}/run",
        json={},
    )
    assert response.status_code == 200
    assert response.json()["run"]["status"] == "UNAVAILABLE"
