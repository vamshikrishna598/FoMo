"""One immutable market date at a time. Keep the last validated EOD snapshot."""

import json
import logging
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from time import monotonic

import requests
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from .eod import SYMBOLS
from .market import NY, surface_ready

router = APIRouter()
lock = Lock()
url = "https://raw.githubusercontent.com/vamshikrishna598/FoMo/market-data/snapshot.json"
seed = Path(__file__).with_name("snapshot.json")
current = None
next_check = 0
issue = False


def validate(data):
    day = date.fromisoformat(data["date"])
    if day >= datetime.now(NY).date() or set(data["books"]) != set(SYMBOLS):
        raise ValueError("Invalid snapshot date or coverage")
    for s, b in data["books"].items():
        if (
            b["asof"] != data["date"]
            or b["symbol"] != s
            or not 0 < b["spot"] <= 100000
            or not surface_ready(b["rows"])
            or b["diagnostics"]["accepted"] != len(b["rows"])
            or not all(
                0 < x["bid"] <= x["ask"]
                and (date.fromisoformat(x["expiry"]) - day).days == x["days"]
                for x in b["rows"]
            )
        ):
            raise ValueError("Invalid dated book")
    return data


def latest():
    global current, next_check, issue
    with lock:
        if current is None and seed.exists():
            current = validate(json.loads(seed.read_text()))
        if monotonic() >= next_check:
            try:
                r = requests.get(url, timeout=(3, 8))
                r.raise_for_status()
                new = validate(r.json())
                if current is None or new["date"] >= current["date"]:
                    current = new
                issue = False
            except (ValueError, KeyError, TypeError, requests.RequestException) as exc:
                logging.warning("EOD update failed (%s)", type(exc).__name__)
                issue = True
            next_check = monotonic() + (90 if issue else 300)
        if current is None:
            raise HTTPException(503, "Snapshot unavailable. Try again shortly.")
        return current, issue


@router.get("/market/{symbol}")
def market(symbol: str, diagnostic: bool = False):
    symbol = symbol.upper()
    if symbol not in SYMBOLS:
        raise HTTPException(422, "Available EOD tickers include " + ", ".join(SYMBOLS) + ".")
    data, failed = latest()
    book = data["books"][symbol]
    warnings = list(book["warnings"])
    if failed:
        warnings.append("Refresh unavailable. Showing the last validated snapshot.")
    if (datetime.now(NY).date() - date.fromisoformat(data["date"])).days > 4:
        warnings.append("Stale snapshot. Review the valuation date.")
    value = dict(book, warnings=warnings)
    if diagnostic:
        value = dict(
            symbol=symbol,
            snapshot_ready=True,
            diagnostics=book["diagnostics"],
            date=data["date"],
            refresh_failed=failed,
        )
    return JSONResponse(value, headers={"Cache-Control": "no-store"})
