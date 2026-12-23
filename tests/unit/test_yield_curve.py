import pytest

from derivpricing.termstructures.yield_curve import YieldCurve


def test_curve_downloads_terms_and_interpolates(monkeypatch) -> None:
    csv = b"Date,3 Mo,6 Mo,1 Yr,2 Yr\n09/11/2026,4.00,4.20,4.40,4.60\n"

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return csv

    monkeypatch.setattr(
        "derivpricing.termstructures.yield_curve.urlopen", lambda *args, **kwargs: Response()
    )
    curve = YieldCurve("https://example.test/treasury.csv")

    assert curve.treasury_data()[1.0] == 0.044
    assert 0.044 < curve.get_interest_rate(1.5) < 0.046


def test_curve_rejects_maturity_outside_data(monkeypatch) -> None:
    monkeypatch.setattr(
        "derivpricing.termstructures.yield_curve.urlopen",
        lambda *args, **kwargs: type("Response", (), {
            "__enter__": lambda self: self,
            "__exit__": lambda self, *args: None,
            "read": lambda self: b"Date,1 Yr,2 Yr\n09/11/2026,4.4,4.6\n",
        })(),
    )
    curve = YieldCurve("https://example.test/treasury.csv")

    with pytest.raises(ValueError, match="between"):
        curve.get_interest_rate(0.5)
