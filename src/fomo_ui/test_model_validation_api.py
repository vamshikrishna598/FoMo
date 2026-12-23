from fastapi.testclient import TestClient

from .app import app

client = TestClient(app)


def test_validation_catalog_is_available_without_running_expensive_tests():
    response = client.get("/api/validation/catalog")
    assert response.status_code == 200
    assert "scopes" in response.json()


def test_validation_run_never_marks_missing_scope_as_pass():
    response = client.post(
        "/api/validation/run",
        json={"scopes": ["does-not-exist"], "fast_only": True},
    )
    assert response.status_code == 422
    assert "Unknown validation scopes" in response.text


def test_validation_run_filters_instrument_aliases():
    response = client.post(
        "/api/validation/run",
        json={"scopes": ["path_products"], "instrument": "asian", "fast_only": True},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["results"]
    assert {row["instrument"].lower() for row in result["results"]} == {"asian"}
