import json

import pytest
from fastapi.testclient import TestClient

from hosted.app import PUBLIC, app, slots
from hosted.prepare import CASES, build


@pytest.fixture(scope="module")
def client():
    build()
    return TestClient(app)


def test_assets(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/").status_code == 200
    runs = json.loads((PUBLIC / "cases.json").read_text())
    assert [r["case_id"] for r in runs] == list(CASES)
    assert round(runs[2]["economic_pnl"], 2) == -149.17
    assert len(client.get("/surface.json").json()) == 125


@pytest.mark.parametrize(
    "product,expected",
    [
        ("european", 5.431281),
        ("barrier", 5.191184),
        ("digital", 0.501958),
        ("american", 5.43),
        ("basket", 4.80),
        ("autocallable", 995.49),
        ("variance", 26422.05),
    ],
)
def test_prices(client, product, expected):
    data = client.get(
        "/price",
        params=dict(
            kind=product,
            vol=20
            if product in ("basket", "autocallable")
            else 30
            if product == "variance"
            else 25,
        ),
    ).json()
    assert data["price"] == pytest.approx(
        expected,
        abs={"autocallable": 4, "american": 0.01, "basket": 0.02, "variance": 0.01}.get(
            product, 0.00001
        ),
    )
    assert len(data["x"]) == len(data["y"])
    if product == "autocallable":
        assert sum(data["y"]) == pytest.approx(100)


def test_limits(client):
    for url in ["/api/portfolios", "/api/pnl/runs", "/docs", "/openapi.json", "/app.py", "/.env"]:
        assert client.get(url).status_code == 404
    assert client.post("/api/pnl/trades", json={}).status_code in (404, 405)
    for query in [
        "kind=european&days=999999",
        "kind=barrier&barrier=101",
        "kind=unknown",
        "kind=digital&vol=nan",
    ]:
        assert client.get("/price?" + query).status_code == 422
    with slots:
        assert client.get("/price?kind=american").status_code == 429
        assert client.get("/healthz").status_code == 200


def test_interactive_repricing(client):
    def call(spot):
        return client.get("/price", params={"kind": "european", "spot": spot}).json()

    start = call(100)
    assert abs(start["tree"] - start["price"]) < 0.01
    assert call(115)["price"] > start["price"]
    assert call(100) == start
