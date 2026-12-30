"""Public calculator. Deliberately separate from the local portfolio server."""

from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from derivpricing.instruments.equity import (
    AmericanOption,
    AsianOption,
    Autocallable,
    BarrierOption,
    BasketOption,
    DigitalOption,
    EuropeanOption,
    LookbackOption,
    VarianceSwap,
)

from .feed import router
from .market_validation import router as validation_router

PUBLIC = Path(__file__).with_name("public")
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)
app.include_router(validation_router)
slots = BoundedSemaphore(1)
PATHS = 20000
Kind = Literal[
    "asian",
    "lookback",
    "european",
    "american",
    "digital",
    "barrier",
    "basket",
    "autocallable",
    "variance",
]


@app.get("/healthz")
def healthy():
    if not all(
        (PUBLIC / f).is_file()
        for f in (
            "index.html",
            "comparisons.js",
            "cases.json",
            "surface.json",
            "demo.js",
            "plotly.js",
            "market_validation.js",
        )
    ):
        raise HTTPException(503, "Demo assets missing")
    return {"ready": True}


@app.get("/price")
def quote(
    kind: Kind,
    spot: float = Query(100, ge=0.01, le=100000),
    strike: float = Query(100, ge=0.01, le=100000),
    days: int = Query(90, ge=7, le=730),
    rate: float = Query(4, ge=0, le=12),
    vol: float = Query(25, ge=2, le=200),
    side: Literal["call", "put"] = "call",
    barrier: float = Query(90, ge=0.001, le=100000),
    dividend: float = Query(0, ge=0, le=50),
    spot_b: float = Query(100, ge=0.01, le=100000),
    vol_b: float = Query(30, ge=2, le=200),
    dividend_b: float = Query(0, ge=0, le=50),
    corr: float = Query(0.5, ge=-0.95, le=0.95),
    coupon: float = Query(2, ge=0, le=10),
    fixed: float = Query(25, ge=2, le=200),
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
            dividend / 100,
            spot_b,
            vol_b / 100,
            dividend_b / 100,
        )
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, "Check the contract terms and market inputs.") from exc
    finally:
        slots.release()


def calculate(kind, s, k, d, r, v, side, b, c, coupon, fixed, q, s2, v2, q2):
    grid = [s * (0.6 + i * 0.01) for i in range(81)]
    sign = 1 if side == "call" else -1

    def payoff(x):
        return max(sign * (x - k), 0)

    if kind == "variance":
        trade = VarianceSwap(fixed, 365, 252, notional=100)
        f, strikes, premiums = trade.flat_strip(s, r, v, q=q)
        fair = trade.strip_variance(f, r, strikes, premiums)
        return dict(
            price=trade.price(fair, r),
            model="Flat option strip",
            x=list(range(101)),
            y=[trade.payoff((i / 100) ** 2) for i in range(101)],
            stats={"Fair variance": fair, "Strike variance": fixed**2, "USD per point": 100},
        )
    if kind in ("basket", "autocallable"):
        args = ([s, s2], r, [v, v2], [[1, c], [c, 1]], [q, q2])
        if kind == "autocallable":
            note = Autocallable((s, s2), (90, 180, 270, 365), coupon)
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
        grid = [(s + s2) / 2 * (0.6 + i * 0.01) for i in range(81)]
        return dict(
            price=result.price,
            model="Monte Carlo",
            x=grid,
            y=list(map(payoff, grid)),
            stats={
                "Basket spot": (s + s2) / 2,
                "Correlation": c,
                "Std. error ($)": result.standard_error,
            },
        )
    if kind == "asian":
        fixings=tuple(range(d-4,d+1))
        result=AsianOption(k,d,side,fixing_days=fixings).price_mc(s,r,v,paths=PATHS,q=q,seed=42)
        return dict(
            price=result.price,
            model="Arithmetic average · Monte Carlo",
            x=grid,
            y=list(map(payoff, grid)),
            stats={"Fixings": 5, "Std. error ($)": result.standard_error},
        )
    if kind == "lookback":
        trade=LookbackOption(k,d,side)
        price=trade.price_analytic(s,r,v,q=q)
        extrema=[s*(1+i*.005*sign) for i in range(81)]
        extrema.sort()
        return dict(price=price,model="Continuous fixed strike",x=extrema,
                    y=list(map(payoff,extrema)),stats={"Initial extreme":s,"Strike":k})
    if kind == "barrier":
        if s <= b:
            raise HTTPException(422, "Set the down barrier below spot for an unbreached option.")
        price = BarrierOption(k, d, side, b, "down_out").price_analytic
        return dict(
            price=price(s, r, v, q=q),
            model="Continuous barrier",
            x=grid,
            y=[payoff(x) if x > b else 0 for x in grid],
            stats={
                "Barrier": b,
                "Distance ($)": s - b,
                "Vanilla value ($)": EuropeanOption(k, d, side).price_bsm(s, r, v, q=q),
            },
        )
    if kind == "european":
        price = EuropeanOption(k, d, side).price_bsm
        model = "Black–Scholes–Merton"
    elif kind == "american":
        option = AmericanOption(k, d, side)
        price = option.price_binomial
        model = "Binomial · 1,000 steps · PDE Greeks"
    else:
        price = DigitalOption(k, d, side, "cash", 1).price_bsm
        model = "Cash digital"
    from functools import partial

    price = partial(price, q=q)
    pv = price(s, r, v)
    h = s * 0.01
    # Keep the ticket PV and risk stencils separate. Every point in the
    # American stencil must use the PDE, including the unbumped value.
    risk = partial(option.price_pde, q=q) if kind == "american" else price
    center = risk(s, r, v) if kind == "american" else pv
    up, down = risk(s + h, r, v), risk(s - h, r, v)
    return dict(
        price=pv,
        model=model,
        tree=EuropeanOption(k, d, side).price_binomial(s, r, v, steps=1000, q=q)
        if kind == "european"
        else None,
        x=grid,
        curve=[price(x, r, v) for x in grid] if kind != "american" else None,
        y=[int(sign * (x - k) > 0) if kind == "digital" else payoff(x) for x in grid],
        stats={
            "Delta": (up - down) / (2 * h),
            "Gamma": (up + down - 2 * center) / h**2,
            "Vega (+1 vol pt)": risk(s, r, v + 0.01) - center,
        },
    )


@app.get("/api/session/binary")
def matched_binary():
    from .binary_quote import lookup
    try:
        return lookup()
    except LookupError:
        return {"available": False}




class Strip(BaseModel):
    forward: float = Field(gt=0,le=100000)
    rate: float = Field(ge=-.05,le=.25)
    rows: list[tuple[float, Literal["put", "call"], float, float]] = Field(
        min_length=10, max_length=2000
    )


@app.post("/api/session/strip")
def strip_result(strip: Strip):
    from .calibration import remaining_strip
    from .market_session import variance
    try:
        vol=remaining_strip(strip.rows,strip.forward,strip.rate)
        return next(variance(vol))
    except (ArithmeticError, ValueError) as error:
        raise HTTPException(422,str(error)) from error


app.mount("/", StaticFiles(directory=PUBLIC, html=True, check_dir=False))
