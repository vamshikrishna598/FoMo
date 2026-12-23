import pytest
from fastapi.testclient import TestClient

from derivpricing.portfolio import Portfolio, Trade

from .app import app
from .pnl_service import PnLService


def test_pnl_demo_catalog_and_case():
    client = TestClient(app)
    response = client.get("/api/pnl/demo/cases")
    assert response.status_code == 200
    assert len(response.json()["cases"]) == 18
    result = client.post("/api/pnl/demo/1?reveal=true")
    assert result.status_code == 200
    assert result.json()["expected_findings_revealed"] is True


def test_pnl_run_save_history_and_exports(tmp_path):
    client = TestClient(app)
    payload = client.post("/api/pnl/demo/16").json()
    saved = client.post("/api/pnl/runs", json=payload)
    assert saved.status_code == 201
    run_id = payload["run"]["run_id"]
    assert client.get(f"/api/pnl/runs/{run_id}").json()["run"]["run_id"] == run_id
    for output in ("json", "csv", "xlsx", "pdf"):
        response = client.get(f"/api/pnl/runs/{run_id}/export?format={output}")
        assert response.status_code == 200
        assert response.content


def test_pnl_demo_run_all_has_independent_manifests():
    client = TestClient(app)
    response = client.post("/api/pnl/demo/run-all")
    assert response.status_code == 200
    runs = response.json()["cases"]
    assert len(runs) == 18
    assert len({item["run"]["run_id"] for item in runs}) == 18


def test_historical_pnl_without_genuine_inputs_is_unavailable():
    client = TestClient(app)
    response = client.post(
        "/api/pnl/portfolios/unavailable/run",
        json={"mode": "HISTORICAL", "opening_snapshot_id": "open", "closing_snapshot_id": "close"},
    )
    assert response.status_code == 422
    assert "archived snapshot-ID maps" in response.text


def test_demo_exposes_raw_inputs_only_on_reveal():
    client = TestClient(app)
    concealed = client.post("/api/pnl/demo/15").json()
    revealed = client.post("/api/pnl/demo/15?reveal=true").json()
    assert "raw_inputs" not in concealed
    assert revealed["expected_findings_revealed"] is True
    assert "raw_inputs" in revealed


def test_saving_demo_persists_detected_exceptions_and_reconciliations():
    client = TestClient(app)
    payload = client.post("/api/pnl/demo/15").json()
    assert payload["contractual_cashflow_control"]["status"] == "FAIL"
    assert payload["exceptions"]
    saved = client.post("/api/pnl/runs", json=payload)
    assert saved.status_code == 201
    exceptions = client.get(
        f"/api/pnl/runs/{payload['run']['run_id']}/exceptions"
    )
    assert exceptions.status_code == 200
    assert len(exceptions.json()["exceptions"]) == len(payload["exceptions"])


class ScenarioMarket:
    ticker = "SCN"
    spot = 100.0
    data_sources = {"spot": "scenario-test"}
    resolved_market_inputs = {}

    def get_rate(self, days):
        return 0.03

    def get_rate_with_source(self, days):
        return 0.03, "scenario-test"

    def get_dividend_yield(self, days):
        return 0.01

    def get_dividend_yield_with_source(self, days):
        return 0.01, "scenario-test"

    def get_iv(self, *args, **kwargs):
        return 0.20


class ScenarioPortfolios:
    market_factory = staticmethod(lambda ticker: ScenarioMarket())

    def get_portfolio(self, portfolio_id):
        return Portfolio(
            portfolio_id=portfolio_id,
            trades=[
                Trade(
                    "scenario-option",
                    "european",
                    "SCN",
                    terms={"strike": 100.0, "days": 30, "option_type": "call"},
                    pricing={
                        "engine": "bsm",
                        "vol_model": "manual",
                        "vol": 0.20,
                    },
                )
            ],
        )


def test_scenario_service_uses_injected_engine_and_independent_endpoint(tmp_path):
    service = PnLService(
        ScenarioPortfolios(),
        store=__import__("derivpricing.pnl", fromlist=["PnLRunStore"]).PnLRunStore(":memory:"),
    )
    result = service.run(
        "scenario",
        {
            "mode": "scenario",
            "method": "sequential",
            "opening_snapshot_id": "scenario-opening",
            "closing_snapshot_id": "scenario-closing",
            "moves": {"spot": 5.0},
        },
    )
    assert result["run"]["mode"] == "SCENARIO"
    assert result["economic_pnl"] > 0
    assert result["endpoint_reconstruction_error"] == pytest.approx(0.0, abs=1e-8)
    assert result["desk_pnl"] is None


def test_scenario_archives_market_and_uses_decimal_volatility(tmp_path):
    from derivpricing.marketdata.snapshot import MarketSnapshot
    from derivpricing.pnl import PnLRunStore

    from .test_api import flat_chain
    from .volatility.archive import SnapshotArchive

    market = MarketSnapshot(
        "SCN", spot=100, option_chain=flat_chain(spot=100),
        rate_curve={"1M": .0431, "1Y": .0431}, dividend_yield=.02,
        as_of="2025-01-02", mode="DEMO",
    )
    market.mode = "LIVE"  # Exercise the live branch with an offline fixture.
    portfolios = ScenarioPortfolios()
    portfolios.market_factory = lambda ticker: market
    service = PnLService(portfolios, store=PnLRunStore(":memory:"))
    service.archive = SnapshotArchive(tmp_path / "archive.db")
    result = service.run("scenario", {"method": "greek", "moves": {"vol": .02, "spot": 1}})
    assert market.mode == "LIVE"
    assert service.archive.count() == 1
    assert result["run"]["opening_timestamp"].startswith("2025-01-02")
    g = result["greek"]
    assert result["lifecycle_pnl"] == pytest.approx(0)
    assert result["endpoint_reconstruction_error"] == pytest.approx(0, abs=1e-8)
    assert result["run"]["settings"]["scenario_archive_ids"]["SCN"] > 0
    assert g["factors"]["vega"] == pytest.approx(g["greeks"]["vega"] * .02)
    assert g["factors"]["vanna"] == pytest.approx(g["greeks"]["vanna"] * .02)
    assert g["factors"]["volga"] == pytest.approx(.5 * g["greeks"]["vomma"] * .02**2)
    # A finite move leaves higher-order terms outside the Greek approximation.
    assert result["explained_pnl"] == pytest.approx(result["economic_pnl"], rel=.005)
    for method in ("sequential", "shapley"):
        exact = service.run("scenario", {
            "method": method, "moves": {"vol": .02, "spot": 1, "time": 1}
        })
        assert exact["explained_pnl"] == pytest.approx(exact["economic_pnl"], abs=1e-8)
        assert exact["endpoint_reconstruction_error"] == pytest.approx(0, abs=1e-8)


def test_daily_close_checks_offsetting_residuals_and_missing_attribution():
    client = TestClient(app)
    data = "date,trade_id,ticker,opening,closing,cash"
    a = "2026-12-21,A,TEST,100,109,1"
    b = "2026-12-21,B,TEST,-50,-54,0"

    def check(text):
        return client.post("/api/pnl/close", json={"csv": text})

    assert check(f"{data}\n{a}").json()["economic_residual"] is None
    r = check(f"{data},spot\n{a},7\n{b},-2").json()
    assert r["economic_pnl"] == r["explained_pnl"] == 6
    assert r["economic_residual"] == 0 and r["gross"] == 4
    for bad in (a, b.replace("21,", "22,"), b + ",1", b[:-1], b[:-1] + "NaN"):
        assert check(f"{data}\n{a}\n{bad}").status_code == 422
