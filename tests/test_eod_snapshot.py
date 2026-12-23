import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from hosted import eod, feed


def test_refuse_partial_response(monkeypatch):
    def get(*a, **kw):
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"query_execution_status": "Error", "rows": [1]},
        )

    monkeypatch.setattr(eod.requests, "get", get)
    monkeypatch.setattr(eod, "sleep", lambda s: None)
    with pytest.raises(ValueError):
        eod.sql("options", "SELECT 1")


def test_calendar():
    pytest.importorskip("exchange_calendars")

    def check(h):
        return eod.session_date(datetime(2026, 12, 28, h, tzinfo=timezone.utc))

    assert check(13) == date(2026, 12, 23)
    assert check(15) == date(2026, 12, 24)


def test_invalid_update_keeps_last(monkeypatch):
    saved = {"date": "2026-12-21"}
    monkeypatch.setattr(feed, "current", saved)
    monkeypatch.setattr(feed, "issue", False)
    monkeypatch.setattr(feed, "next_check", 0)
    monkeypatch.setattr(
        feed.requests,
        "get",
        lambda *a, **kw: SimpleNamespace(
            raise_for_status=lambda: None, json=lambda: {"date": "2026-12-22", "books": {}}
        ),
    )
    assert feed.latest() == (saved, True)


def test_eod_rejects_unknown():
    with pytest.raises(feed.HTTPException) as err:
        feed.market("QQQ")
    assert err.value.status_code == 422


def test_seed():
    data = feed.validate(json.loads(feed.seed.read_text()))
    for book in data["books"].values():
        assert book["diagnostics"]["surface_ready"]
        for row in book["rows"]:
            assert row["premium"] == pytest.approx((row["bid"] + row["ask"]) / 2)
            assert row["basis"] == "Mid"
