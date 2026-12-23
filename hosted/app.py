"""Public calculator. Deliberately separate from the local portfolio server."""

from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles

from derivpricing.instruments.equity import (
    AmericanOption,
    Autocallable,
    BarrierOption,
    BasketOption,
    DigitalOption,
    EuropeanOption,
    VarianceSwap,
)

PUBLIC = Path(__file__).with_name("public")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
slots = BoundedSemaphore(1)
PATHS = 20000
Kind = Literal["european", "american", "digital", "barrier", "basket", "autocallable", "variance"]


@app.get("/healthz")
def healthy():
    if not all(
        (PUBLIC / f).is_file()
        for f in ("index.html", "cases.json", "surface.json", "demo.js", "plotly.js")
    ):
        raise HTTPException(503, "Demo assets missing")
    return {"ready": True}


@app.get("/price")
def quote(
    kind: Kind,
    spot: float = Query(100, ge=20, le=500),
    strike: float = Query(100, ge=20, le=500),
    days: int = Query(90, ge=7, le=730),
    rate: float = Query(4, ge=0, le=12),
    vol: float = Query(25, ge=5, le=80),
    side: Literal["call", "put"] = "call",
    barrier: float = Query(90, ge=1, le=499),
    corr: float = Query(0.5, ge=-0.95, le=0.95),
    coupon: float = Query(2, ge=0, le=10),
    fixed: float = Query(25, ge=5, le=80),
):
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "Desk busy. Reprice in a moment.")
    try:
        return calculate(
            kind,
            spot,
            strike,
            days,
            rate / 100,
            vol / 100,
            side,
            barrier,
            corr,
            coupon / 100,
            fixed / 100,
        )
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, "Check the contract terms and market inputs.") from exc
    finally:
        slots.release()


def calculate(kind, s, k, d, r, v, side, b, c, coupon, fixed):
    grid = [s * (0.6 + i * 0.01) for i in range(81)]
    sign = 1 if side == "call" else -1

    def payoff(x):
        return max(sign * (x - k), 0)

    if kind == "variance":
        trade = VarianceSwap(fixed, 365, 252, notional=100)
        f, strikes, premiums = trade.flat_strip(100, r, v)
        fair = trade.strip_variance(f, r, strikes, premiums)
        return dict(
            price=trade.price(fair, r),
            model="Flat option strip",
            x=list(range(101)),
            y=[trade.payoff((i / 100) ** 2) for i in range(101)],
            stats={"Fair variance": fair, "Strike variance": fixed**2, "USD per point": 100},
        )
    if kind in ("basket", "autocallable"):
        args = ([s, 100], r, [v, 0.30], [[1, c], [c, 1]])
        if kind == "autocallable":
            note = Autocallable((100, 100), (90, 180, 270, 365), coupon)
            result = note.price_mc(*args, paths=PATHS, seed=42)
            return dict(
                price=result.price,
                model="Monte Carlo",
                x=["90d", "180d", "270d", "Maturity"],
                y=[100 * p for p in (*result.call_probabilities, result.maturity_probability)],
                stats={
                    "Loss probability (%)": result.loss_probability * 100,
                    "Expected life (years)": result.expected_life_years,
                    "Std. error ($)": result.standard_error,
                },
            )
        basket = BasketOption(k, d, side, (0.5, 0.5))
        result = basket.price_mc(*args, paths=PATHS, seed=42)
        grid = [(x + 100) / 2 for x in grid]
        return dict(
            price=result.price,
            model="Monte Carlo",
            x=grid,
            y=list(map(payoff, grid)),
            stats={
                "Basket spot": (s + 100) / 2,
                "Correlation": c,
                "Std. error ($)": result.standard_error,
            },
        )
    if kind == "barrier":
        if s <= b:
            raise HTTPException(422, "Set the down barrier below spot for an unbreached option.")
        price = BarrierOption(k, d, side, b, "down_out").price_analytic
        return dict(
            price=price(s, r, v),
            model="Continuous barrier",
            x=grid,
            y=[payoff(x) if x > b else 0 for x in grid],
            stats={
                "Barrier": b,
                "Distance ($)": s - b,
                "Vanilla value ($)": EuropeanOption(k, d, side).price_bsm(s, r, v),
            },
        )
    if kind == "european":
        price = EuropeanOption(k, d, side).price_bsm
        model = "Black–Scholes–Merton"
    elif kind == "american":
        price = AmericanOption(k, d, side).price_binomial
        model = "Binomial · 1,000 steps"
    else:
        price = DigitalOption(k, d, side, "cash", 1).price_bsm
        model = "Cash digital"
    pv = price(s, r, v)
    h = s * 0.01
    up, down = price(s + h, r, v), price(s - h, r, v)
    return dict(
        price=pv,
        model=model,
        tree=EuropeanOption(k, d, side).price_binomial(s, r, v, steps=1000)
        if kind == "european"
        else None,
        x=grid,
        curve=[price(x, r, v) for x in grid] if kind != "american" else None,
        y=[int(sign * (x - k) > 0) if kind == "digital" else payoff(x) for x in grid],
        stats={
            "Delta": (up - down) / (2 * h),
            "Gamma": (up + down - 2 * pv) / h**2,
            "Vega (+1 vol pt)": price(s, r, v + 0.01) - pv,
        },
    )


app.mount("/", StaticFiles(directory=PUBLIC, html=True, check_dir=False))
