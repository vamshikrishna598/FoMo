"""One immutable market date at a time. Keep the last validated EOD snapshot."""

import json
import logging
import math
import os
import re
from datetime import date, datetime
from pathlib import Path
from threading import Lock
from time import monotonic

import requests
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from .eod import SYMBOLS
from .snapshot_math import NY, surface_ready

router = APIRouter()
lock = Lock()
repository=os.getenv("FOMO_REPOSITORY","vamshikrishna598/FoMo")
if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
    raise ValueError("Invalid repository")
url = f"https://raw.githubusercontent.com/{repository}/market-data/snapshot.json"
seed = Path(__file__).with_name("snapshot.json")
current = None
next_check = 0
issue = False


def validate(data):
    if not isinstance(data, dict) or not str(data.get("credit", "")).startswith(
        "post-no-preference/options + stocks · DoltHub"
    ):
        raise ValueError("Expected a dated DoltHub options and stocks snapshot")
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
    if 'comparisons' in data:
        from .daily import KINDS
        rows=data['comparisons']
        if set(rows) != set(KINDS):
            raise ValueError("Missing products")
        for key,x in rows.items():
            if (
                x["kind"] != key
                or x["date"] != data["date"]
                or x["basis"] not in ("unavailable", "proxy", "model", "direct", "related")
            ):
                raise ValueError("Mixed session or basis")
            if 'tradeStudy' in x:
                from .traded import checked
                study=x['tradeStudy']
                session=date.fromisoformat(study['session'])
                if key not in ('basket','autocallable') or (key=='basket' and session!=day):
                    raise ValueError('Unexpected trade session')
                if len(study["rows"]) > 2 or len({r["slot"] for r in study["rows"]}) != len(
                    study["rows"]
                ):
                    raise ValueError('Duplicate contract')
                for trade in study['rows']:
                    if date.fromisoformat(checked(trade)['day'])>session:
                        raise ValueError('Future trade')
            if not isinstance(x['inputs'],list) or not isinstance(x['sources'],dict):
                raise ValueError("Missing source")
            if x['basis']!='unavailable' and not (math.isfinite(x['price']) and x['price']>=0):
                raise ValueError("Invalid model")
            if x['basis'] in ('direct','proxy','related'):
                if not (math.isfinite(x["market"]) and x["market"] > 0):
                    raise ValueError("Bad quote")
            elif x["market"] is not None:
                raise ValueError("Unexpected quote")
            if x['skip']!=(x['basis'] in ('model','related','unavailable')):
                raise ValueError("Invalid comparison")
            if "bid" in x and not (
                0 < x["bid"] <= x["ask"] and math.isclose((x["ask"] + x["bid"]) / 2, x["market"])
            ):
                raise ValueError("Invalid midpoint")
        json.dumps(rows,allow_nan=False)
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
                if current and (
                    new["date"] < current["date"]
                    or (
                        new["date"] == current["date"]
                        and current.get("comparisons")
                        and not new.get("comparisons")
                    )
                ):
                    raise ValueError("Old or incomplete file")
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
    value = dict(
        book, warnings=warnings, refresh_failed=failed, comparisons=data.get("comparisons", {})
    )
    if "expiry_review" not in value:
        from .expiry_review import archived
        report = archived(book)
        if report is not None:
            value["expiry_review"] = report
    from .priority import NAMES, history
    if symbol in NAMES:
        value["priority_history"] = history(book)
    if diagnostic:
        value = dict(
            symbol=symbol,
            snapshot_ready=True,
            diagnostics=book["diagnostics"],
            date=data["date"],
            refresh_failed=failed,
        )
    return JSONResponse(value, headers={"Cache-Control": "no-store"})


@router.get("/api/comparisons")
def comparisons():
    data,failed=latest()
    return JSONResponse({"date":data["date"],"rows":data.get("comparisons",{}),
        "refresh_failed":failed,"age_days":(datetime.now(NY).date()-date.fromisoformat(data["date"])).days},
        headers={"Cache-Control":"no-store"})
