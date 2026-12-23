from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hosted import market, session


@pytest.mark.parametrize(
    "reason,second_ok,tries",
    [
        ("invalid_crumb", True, 2),
        ("invalid_cookie", False, 2),
        ("feature_access_denied", False, 1),
        ("rate_limit", False, 1),
        ("unspecified", False, 1),
    ],
)
def test_session_recovery(monkeypatch, reason, second_ok, tries):
    calls = []

    def fetch(symbol, diag):
        calls.append(symbol)
        ok = second_ok and len(calls) == 2
        diag["listing"] = (
            [{"http": 200}]
            if ok
            else [{"http": 429 if reason == "rate_limit" else 401, "reason": reason}]
        )
        diag["accepted"] = int(ok)
        return dict(diagnostics=diag, warnings=[], rows=[1] if ok else [])

    renew = Mock(return_value="renewed")
    monkeypatch.setattr(market, "snapshot", fetch)
    monkeypatch.setattr(session, "renew", renew)
    diag = {}
    r = market.load("AMZN", diag)
    assert len(calls) == tries and renew.call_count == tries - 1
    assert r["diagnostics"] is diag
    assert bool(r["rows"]) == second_ok
    if tries == 2:
        assert diag["recovery"]["outcome"] == ("recovered" if second_ok else "no_ivs")


def test_session_cache_and_cooldown(monkeypatch):
    old = Mock()
    fresh = Mock()
    cache = Mock()
    client = SimpleNamespace(
        _logged_in=False,
        _cookie_lock=Lock(),
        _session=old,
        _cookie=True,
        _crumb="test",
        _cookie_strategy="csrf",
    )
    monkeypatch.setattr(session, "_cache", object())
    monkeypatch.setattr(session, "_next_reset", 0)
    monkeypatch.setattr(
        session,
        "yf",
        SimpleNamespace(
            __version__="1.9.0",
            data=SimpleNamespace(YfData=lambda: client, new_session=lambda: fresh),
            cache=SimpleNamespace(get_cookie_cache=lambda: cache),
        ),
    )
    assert session.renew() == "renewed"
    assert client._session is fresh and client._crumb is None and client._cookie is None
    assert client._cookie_strategy == "basic"
    assert session.renew() == "cooldown"
    cache.store.assert_called_once_with("curlCffi", None)
    old.close.assert_called_once()


def test_surface_check():
    def points(day, start):
        return [dict(days=day, fit=0.25, log_moneyness=x / 100) for x in range(start, start + 5)]

    a = points(30, 0)
    assert not market.surface_ready(a)
    assert not market.surface_ready(a + points(90, 5))
    assert market.surface_ready(a + points(90, 1))
