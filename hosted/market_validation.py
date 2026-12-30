"""Held-out market quote comparisons for the public, read-only pricing desk.

Every other distinct strike in an expiry is reserved for evaluation. Training
IVs are inverted from other listed American premiums with FoMo's CRR tree.
The published all-strike SVI fit and target IV are deliberately never used.
"""

import json
from collections import defaultdict
from datetime import date, datetime
from functools import lru_cache
from math import isfinite, log, sqrt
from threading import BoundedSemaphore

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from scipy.optimize import brentq

from derivpricing.instruments.equity import AmericanOption, EuropeanOption

from . import feed
from .eod import SYMBOLS
from .snapshot_math import NY

router = APIRouter()
slots = BoundedSemaphore(1)
TREE_STEPS = 300
METHOD = "Alternating-strike holdout; American CRR IV; log-strike interpolation"
LIMITATIONS = [
    "Market references are historical bid/ask midpoints, not executed trades.",
    "Listed stock and ETF options are American exercise. European values are reference only.",
    "The withheld strike (all sides) is excluded from calibration. Its published SVI fit "
    "and observed IV are not used. No extrapolation beyond usable training strikes.",
    "The comparison tests pricing/interpolation on the same dated market snapshot; "
    "it is not a separate market-data vendor or a forward-looking backtest.",
    "Rates are Treasury proxies; dividends use the snapshot's continuous yield assumption. "
    "Discrete dividend events and borrow costs are not separately modeled.",
    "Inside the bid/ask spread is a descriptive result, not a formal IPV approval.",
]


def positive(value):
    return (
        isinstance(value, (float, int))
        and not isinstance(value, bool)
        and isfinite(value)
        and value > 0
    )


def valid_quote(row):
    return (
        row.get("basis") == "Mid"
        and positive(row.get("strike"))
        and positive(row.get("days"))
        and positive(row.get("bid"))
        and positive(row.get("ask"))
        and row["ask"] >= row["bid"]
        and row.get("option_type") in ("put", "call")
        and isinstance(row.get("rate"), (float, int))
        and isfinite(row["rate"])
    )


def mid(row):
    return (row["bid"] + row["ask"]) / 2


def tree_price(row, spot, q, vol):
    return AmericanOption(row["strike"], row["days"], row["option_type"]).price_binomial(
        spot, row["rate"], vol, steps=TREE_STEPS, q=q
    )


def training_iv(row, spot, q):
    premium = mid(row)

    def error(iv):
        return tree_price(row, spot, q, iv) - premium

    try:
        # CRR requires a sufficiently large volatility relative to carry.
        floor = max(
            0.0001,
            abs(row["rate"] - q) * sqrt(row["days"] / (365 * TREE_STEPS)) * 1.001,
        )
        if floor >= 3 or error(floor) >= 0 or error(3.0) <= 0:
            return None
        return float(brentq(error, floor, 3.0, xtol=1e-7))
    except (ValueError, ArithmeticError):
        return None


def compare_book(book):
    """Compare disjoint held-out strikes, reporting unavailable targets explicitly."""
    spot = book["spot"]
    q = book["dividend"]
    groups = defaultdict(list)
    # Snapshot rows describe options from the same source and market session.
    # Group all sides of the same strike together to avoid leakage via parity.
    for row in book["rows"]:
        groups[row["expiry"]].append(row)

    output = []
    counts = dict(
        quoted=len(book["rows"]),
        usable=0,
        training=0,
        training_inverted=0,
        withheld=0,
        compared=0,
        unavailable=0,
        excluded=0,
    )
    for expiry, rows in sorted(groups.items()):
        rows = [row for row in rows if valid_quote(row)]
        counts["usable"] += len(rows)
        by_strike = defaultdict(list)
        for row in rows:
            by_strike[row["strike"]].append(row)
        strikes = sorted(by_strike)
        training_strikes = set(strikes[::2])
        if strikes:
            training_strikes.add(strikes[-1])  # bracket the holdouts at both edges
        knots = {}
        for strike in sorted(training_strikes):
            quotes = by_strike[strike]
            counts["training"] += len(quotes)
            vols = [training_iv(row, spot, q) for row in quotes]
            successful = [v for v in vols if v is not None]
            counts["training_inverted"] += len(successful)
            if successful:
                knots[strike] = sum(successful) / len(successful)

        # On a tiny slice all quoted strikes are training; count this honestly.
        for strike in strikes:
            if strike in training_strikes:
                continue
            left = max((k for k in knots if k < strike), default=None)
            right = min((k for k in knots if k > strike), default=None)
            for row in by_strike[strike]:
                counts["withheld"] += 1
                market_mid = mid(row)
                item = {
                    "expiry": expiry,
                    "days": row["days"],
                    "strike": strike,
                    "side": row["option_type"],
                    "bid": row["bid"],
                    "ask": row["ask"],
                    "market_mid": market_mid,
                    "rate": row["rate"],
                    "training_left": left,
                    "training_right": right,
                    "training_left_iv": knots.get(left),
                    "training_right_iv": knots.get(right),
                    "model_iv": None,
                    "model_price": None,
                    "european_reference": None,
                    "difference": None,
                    "relative_difference": None,
                    "inside_spread": None,
                    "status": "Unavailable",
                    "reason": "No bracketing training IVs",
                }
                if left is not None and right is not None:
                    weight = log(strike / left) / log(right / left)
                    iv = knots[left] + weight * (knots[right] - knots[left])
                    try:
                        price = float(tree_price(row, spot, q, iv))
                        european = float(
                            EuropeanOption(strike, row["days"], row["option_type"]).price_bsm(
                                spot, row["rate"], iv, q=q
                            )
                        )
                        if not isfinite(price) or price < 0 or not isfinite(european):
                            raise ValueError("Nonfinite valuation")
                        diff = price - market_mid
                        inside = row["bid"] - 1e-9 <= price <= row["ask"] + 1e-9
                        item.update(
                            model_iv=iv,
                            model_price=price,
                            european_reference=european,
                            difference=diff,
                            relative_difference=diff / market_mid,
                            inside_spread=inside,
                            status="In spread" if inside else "Outside spread",
                            reason=None,
                        )
                        counts["compared"] += 1
                    except (ValueError, ArithmeticError):
                        item["reason"] = "Model valuation unavailable"
                if item["model_price"] is None:
                    counts["unavailable"] += 1
                output.append(item)

    counts["excluded"] = counts["quoted"] - counts["usable"]
    completed = [row for row in output if row["difference"] is not None]
    n = len(completed)
    inside = sum(row["inside_spread"] for row in completed)
    return {
        "symbol": book["symbol"],
        "asof": book["asof"],
        "spot": spot,
        "curve_date": book["curve_date"],
        "dividend_yield": q,
        "quote_type": "Bid/ask midpoint",
        "currency": "USD",
        "unit": "per share",
        "exercise_style": "American",
        "method": METHOD,
        "tree_steps": TREE_STEPS,
        "counts": counts,
        "summary": {
            "inside_spread": inside,
            "outside_spread": n - inside,
            "inside_fraction": inside / n if n else None,
            "mae": sum(abs(row["difference"]) for row in completed) / n if n else None,
            "rmse": sqrt(sum(row["difference"] ** 2 for row in completed) / n) if n else None,
        },
        "rows": output,
        "limitations": LIMITATIONS,
    }


@lru_cache(maxsize=14)
def cached_comparison(serialized_book):
    return compare_book(json.loads(serialized_book))


@router.get("/market-validation/{symbol}")
def market_validation(symbol: str):
    symbol = symbol.upper()
    if symbol not in SYMBOLS:
        raise HTTPException(422, "Available EOD tickers include " + ", ".join(SYMBOLS) + ".")
    data, refresh_failed = feed.latest()
    book = data["books"][symbol]
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "Market validation busy. Retry shortly.")
    try:
        payload = cached_comparison(json.dumps(book, sort_keys=True, allow_nan=False))
    finally:
        slots.release()
    stale = (datetime.now(NY).date() - date.fromisoformat(data["date"])).days > 4
    return JSONResponse(
        {
            **payload,
            "source": "DoltHub post-no-preference/options + stocks",
            "credit": data["credit"],
            "refresh_failed": refresh_failed,
            "stale": stale,
            "warnings": list(book["warnings"]),
        },
        headers={"Cache-Control": "no-store"},
    )
