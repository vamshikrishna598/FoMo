"""Reconcile demo 3 to a separate closed-form calculation with no market feed."""

from math import exp, isclose, log, sqrt
from statistics import NormalDist

from derivpricing.pnl.demo import run_demo_case


def call_value(spot, vol):
    """USD position value for one 30-day call, 100 shares, continuous carry."""
    strike, rate, dividend, years = 100, 0.04, 0.01, 30 / 365
    scale = vol * sqrt(years)
    d1 = (log(spot / strike) + (rate - dividend + vol**2 / 2) * years) / scale
    cdf = NormalDist().cdf
    return 100 * (
        spot * exp(-dividend * years) * cdf(d1)
        - strike * exp(-rate * years) * cdf(d1 - scale)
    )


def main():
    run = run_demo_case(3)
    opening, closing = call_value(100, 0.25), call_value(95, 0.30)
    spot_first, vol_first = call_value(95, 0.25), call_value(100, 0.30)
    # Average the two possible orders. This demo has no time roll or cash flows.
    spot = ((spot_first - opening) + (closing - vol_first)) / 2
    vol = ((vol_first - opening) + (closing - spot_first)) / 2
    checks = {
        "Opening": (opening, run["opening_value"]),
        "Closing": (closing, run["closing_value"]),
        "Economic P&L": (closing - opening, run["economic_pnl"]),
        "Sequential P&L": (closing - opening, run["sequential"]["change"]),
        "Shapley spot": (spot, run["shapley"]["factors"]["spot"]),
        "Shapley volatility": (vol, run["shapley"]["factors"]["vol"]),
    }
    for label, (expected, actual) in checks.items():
        if not isclose(expected, actual, rel_tol=0, abs_tol=0.0001):
            raise ValueError(f"{label} differs: reference {expected}, engine {actual}")
        print(f"{label:24} {actual:10.2f} USD")
    print(f"Opening Greeks residual  {closing - opening - run['greek']['estimate']:10.2f} USD")


if __name__ == "__main__":
    main()
