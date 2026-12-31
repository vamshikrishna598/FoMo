"""Build a dated, all-or-nothing market snapshot from DoltHub and US Treasury."""

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from time import sleep
from types import SimpleNamespace

import pandas as pd
import requests

from .snapshot_math import (
    NY,
    calibrate,
    extract,
    fetch_treasury_yield_curve,
    interpolate_rate_curve,
    surface_ready,
)

SYMBOLS = ("AMZN", "NVDA", "AAPL", "MSFT", "META", "TSLA", "SPY")
SOURCE = "https://www.dolthub.com/api/v1alpha1/post-no-preference"
CREDIT = (
    "post-no-preference/options + stocks · DoltHub · filtered and calibrated by FoMo · "
    "CC BY-SA 4.0 https://creativecommons.org/licenses/by-sa/4.0/"
)


def session_date(now):
    import exchange_calendars as xc

    market = xc.get_calendar("XNYS")
    local = now.astimezone(NY).date()
    latest = market.date_to_session(str(local), direction="previous")
    if now < market.session_open(latest):
        latest = market.previous_session(latest)
    return market.previous_session(latest).date()


def sql(db, query):
    for attempt in range(3):
        try:
            return _query(db, query)
        except (requests.RequestException, ValueError):
            if attempt == 2:
                raise
            sleep(5 * (attempt + 1))


def _query(db, query):
    r = requests.get(f"{SOURCE}/{db}/master", params={"q": query}, timeout=(12, 145))
    r.raise_for_status()
    reply = r.json()
    if reply.get("query_execution_status") != "Success" or len(reply["rows"]) >= 999:
        raise ValueError("Incomplete DoltHub query")
    return reply["rows"]


def contracts(symbol, day):
    if symbol not in SYMBOLS or type(day) is not date:
        raise ValueError("Unexpected symbol or date")
    return sql(
        "options",
        "SELECT date,act_symbol,expiration,strike,call_put,bid,ask FROM option_chain "
        f"WHERE date='{day}' AND act_symbol='{symbol}' LIMIT 999",
    )


def build_one(symbol, day, spot, chain, curve):
    if not 0.01 <= spot <= 100000 or not chain:
        raise ValueError(f"{symbol} missing spot or chain")
    frame = pd.DataFrame(chain)
    if (
        set(frame.date) != {day.isoformat()}
        or set(frame.act_symbol) != {symbol}
        or not set(frame.call_put) <= {"Call", "Put"}
        or frame.duplicated(["expiration", "strike", "call_put"]).any()
    ):
        raise ValueError(f"{symbol} mixed or duplicate contracts")
    rows = []
    counts = Counter()
    rates = {d: float(interpolate_rate_curve(curve, d)[0]) for d in (30, 90, 180, 365)}
    for expiry, group in frame.groupby("expiration"):
        d = (date.fromisoformat(expiry) - day).days
        if not 7 <= d <= 730:
            continue
        rates[d] = float(interpolate_rate_curve(curve, d)[0])
        pair = SimpleNamespace(
            calls=group[group.call_put == "Call"], puts=group[group.call_put == "Put"]
        )
        # No last prices or vendor IVs. Use two-sided OTM quotes only.
        accepted = extract(pair, d, expiry, spot, rates[d], 0, datetime.now(timezone.utc), counts)
        marks = {(float(x.strike), x.call_put.lower()): x for x in group.itertuples()}
        for row in accepted:
            mark = marks[row["strike"], row["option_type"]]
            row.update(bid=float(mark.bid), ask=float(mark.ask))
            # Preserve the opposite target book for display only, outside the IV fit.
            if symbol == 'SPY' and row['option_type'] == 'put':
                other = marks.get((row['strike'],'call'))
                if other is not None and pd.notna(other.bid) and pd.notna(other.ask):
                    bid, ask = float(other.bid), float(other.ask)
                    if 0 < bid <= ask < float('inf'):
                        row['opposite'] = dict(bid=bid,ask=ask)
        rows.extend(accepted)
    calibrate(rows)
    if not surface_ready(rows):
        raise ValueError(f"{symbol} lacks overlapping fitted expiries")
    return dict(
        symbol=symbol,
        spot=spot,
        asof=day.isoformat(),
        dividend=0,
        rates=rates,
        curve_date=str(curve.index[-1].date()),
        rows=rows,
        warnings=["Zero dividend yield assumed. Listed options use European-equivalent IV."],
        diagnostics=dict(
            accepted=len(rows),
            fitted=sum(x["fit"] is not None for x in rows),
            surface_ready=True,
            filters=dict(counts),
            raw=len(chain),
            source="DoltHub",
        ),
    )


def assemble(day, spots, chains, curve):
    closes = {x["act_symbol"]: float(x["close"]) for x in spots if x["date"] == str(day)}
    if set(closes) != set(SYMBOLS) or len(spots) != len(SYMBOLS):
        raise ValueError("Missing or mixed-date close")
    if not 0 <= (day - curve.index[-1].date()).days <= 7:
        raise ValueError("Invalid curve date")
    books = {s: build_one(s, day, closes[s], chains[s], curve) for s in SYMBOLS}
    return dict(date=str(day), credit=CREDIT, books=books)


def build(day):
    names = ",".join(f"'{s}'" for s in SYMBOLS)
    spots = sql(
        "stocks",
        f"SELECT date,act_symbol,close FROM ohlcv WHERE date='{day}' AND act_symbol IN ({names})",
    )
    curve = fetch_treasury_yield_curve(10, valuation_date=day)
    with ThreadPoolExecutor(3) as pool:
        chains = dict(zip(SYMBOLS, pool.map(lambda s: contracts(s, day), SYMBOLS), strict=True))
    return assemble(day, spots, chains, curve)


def publish(path, target, *, external=True):
    # A rerun for the same session retries missing side feeds without refetching the book.
    from .daily import generate
    from .feed import validate
    prior=json.loads(path.read_text()) if path.exists() else None
    if prior and prior["date"]>str(target):
        validate(prior)
        return
    data=build(target) if not prior or prior["date"]<str(target) else dict(prior)
    if data["date"] != str(target):
        raise ValueError("Unexpected snapshot date")
    data.pop('comparisons',None)
    validate(data)
    data["comparisons"]=generate(data,external=external,prior=prior)
    if external:
        from .expiry_review import attach
        from .priority import update as update_history
        for book in data["books"].values():
            if not book.get("expiry_review"):
                attach(book)
            update_history(book,(prior or {}).get("books",{}).get(book["symbol"]))
        from .traded import update
        update(data,prior)
        from .vanilla_replay import publish as publish_fills
        publish_fills(data,prior)
    validate(data)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(data,allow_nan=False,separators=(",",":"))+"\n")
    temp.replace(path)
    for key,item in data["comparisons"].items():
        print(target,key,item["basis"],item["code"],item["price"],item["market"])


if __name__=="__main__":
    publish(Path("snapshot.json"),session_date(datetime.now(timezone.utc)))
