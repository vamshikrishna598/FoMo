"""Expiry holdouts. The target book is scored only after fitting its peers."""

from datetime import date, timedelta
from math import exp, log, sqrt

import numpy as np
import pandas as pd

from derivpricing.analytics.american_iv import adjusted_spot, american_iv, american_price
from derivpricing.analytics.implied_vol import volEngine
from derivpricing.analytics.local_smile import local_smile
from derivpricing.models.black_scholes import BlackScholesModel

from .event_calendar import event_day

NAMES = ("AAPL", "AMZN", "SPY")


def earnings(symbol, asof):
    # Archived estimates only. Do not apply the Dec 26 calendar to older books.
    previous = {"AAPL": date(2026, 1, 29), "AMZN": date(2026, 2, 5)}
    if symbol not in previous or not date(2026, 12, 1) <= asof <= date(2027, 1, 27):
        return []
    if asof < date(2026, 12, 28):
        anchor = previous[symbol] + timedelta(weeks=52)
        # Before the dated estimates, allow the equivalent week or the following week.
        return [anchor, anchor + timedelta(weeks=1)]
    if symbol == "AAPL":
        return [date(2027, 1, 28), date(2027, 2, 4)]
    return [date(2027, 2, 4)]


def spy_cash(asof):
    # Estimate the Dec 18 payout from the prior known Sep distribution.
    # No regular ex-date between Dec 19 and the February expiries.
    if date(2026, 12, 1) <= asof < date(2026, 12, 18):
        return [((date(2026, 12, 18) - asof).days, 1.88883)]
    return []


def prepare_spy(df, spot, cash):
    df = df.copy()
    for i, r in df.iterrows():
        iv = american_iv(spot, r.strike, r.days, r.rate, r.option_type, r.premium, cash)
        forward = adjusted_spot(spot, r.days, r.rate, cash) * exp(r.rate * r.days / 365)
        df.loc[i, ["iv_mid", "forward", "log_moneyness", "total_variance"]] = [
            iv,
            forward,
            log(r.strike / forward),
            iv * iv * r.days / 365,
        ]
    return df


def surface(training, spot):
    engine = volEngine.__new__(volEngine)
    engine.spot = spot
    engine.vols_df = training
    engine.calibrate_svi()
    if any(engine.svi_surface_checks().values()):
        raise ValueError("Unsafe training surface")
    return engine


def event_iv(engine, days, strike, events):
    ordinary = engine.get_svi_iv(days, strike, 0)
    if ordinary is None or not events:
        return ordinary
    # A single convex variance blend at all strikes preserves screened SVI bounds.
    # Average the two baseline variance-rate assumptions (near and far tenor).
    dates = engine.svi_params.days
    lo, hi = dates[dates < days].max(), dates[dates > days].min()
    # The measured increment is conditional on the two observed maturities.
    # An announcement before the near expiry is already in both quotes, and
    # one after the far expiry cannot contribute to this interval.
    events = [e for e in events if lo < e <= hi]
    if not events:
        return ordinary
    atm = []
    for d in [lo, hi]:
        df = engine.svi_quotes[engine.svi_quotes.days == d]
        v = engine.get_svi_iv(d, df.forward.iloc[0], 0)
        if v is None:
            raise ValueError("No ATM overlap")
        atm.append(d * v * v)
    first, last = atm
    if last <= first or first / lo >= last / hi:
        return ordinary
    # Ratio of excess variance using far vs near rate equals lo/hi.
    ratio = 0.5 * (1 + lo / hi)
    variances = []
    for e in events:
        shifted = engine.get_svi_iv(days, strike, 0, event_day=e)
        variances.append((1 - ratio) * ordinary**2 + ratio * shifted**2)
    return sqrt(float(np.mean(variances)))


def measure(rows):
    if not rows:
        return None
    delta = np.array([price - r.premium for r, price in rows])
    rel = 100 * np.abs(delta) / np.array([r.premium for r, _ in rows])
    return dict(
        priced=len(rows),
        inside=int(sum(r.bid <= p <= r.ask for r, p in rows)),
        under5=int(sum(rel < 5)),
        both=int(
            sum(r.bid <= p <= r.ask and error < 5 for (r, p), error in zip(rows, rel, strict=True))
        ),
        median=float(np.median(rel)),
        abs_pct_sum=float(rel.sum()),
        premium_mae=float(np.mean(np.abs(delta))),
    )


def evaluate(book):
    symbol = book["symbol"]
    asof = date.fromisoformat(book["asof"])
    spot = book["spot"]
    if symbol not in NAMES or book["dividend"] != 0:
        raise ValueError("Unsupported convention")
    df = pd.DataFrame(book["rows"]).drop(columns=["svi", "fit"], errors="ignore")
    if not all(
        r.basis == "Mid"
        and 0 < r.bid <= r.ask
        and abs(r.premium - (r.bid + r.ask) / 2) < 1e-8
        and (date.fromisoformat(r.expiry) - asof).days == r.days
        for r in df.itertuples()
    ):
        raise ValueError("Inconsistent session or mark")
    tenors = sorted(df.days.unique())
    if len(tenors) < 3:
        raise ValueError("Need bracketing maturities")
    days = int(tenors[-2])
    target = df[(df.days == days) & ((df.ask - df.bid) <= 0.5 * df.premium)]
    if target.empty:
        raise ValueError("Empty holdout")
    training = df[df.days != days].sort_values(["days", "strike"]).copy()
    spy = symbol == "SPY"
    cash = spy_cash(asof) if spy else []
    estimates = earnings(symbol, asof)
    events = [(e - asof).days + 1 / 24 for e in estimates]
    # For a holdout inside the uncertain announcement window, retain ordinary
    # interpolation and report the ambiguity. Do not select the better calendar.
    uncertain = bool(events and min(events) <= days < max(events))
    if uncertain:
        events = []
    old = surface(training, spot)
    adjusted = prepare_spy(training, spot, cash) if spy else training
    spline = local_smile(adjusted, days) if spy else None
    new = surface(adjusted, spot) if spy and spline is None else old
    before, after = [], []
    original = event_day(symbol, asof)
    for r in target.itertuples():
        base = old.get_svi_iv(days, r.strike, 0, event_day=original)
        iv = spline(r.strike) if spline else event_iv(new, days, r.strike, events)
        if base is None or iv is None:
            continue

        def black(v):
            m = BlackScholesModel(spot, r.strike, r.rate, v, days / 365)
            return m.BSM_call() if r.option_type == "call" else m.BSM_put()

        price = (
            american_price(spot, r.strike, days, r.rate, r.option_type, iv, cash)
            if spy
            else black(iv)
        )
        before.append((r, black(base)))
        after.append((r, price))
    return dict(
        asof=book["asof"],
        symbol=symbol,
        expiry=target.expiry.iloc[0],
        eligible=len(target),
        before=measure(before),
        after=measure(after),
        estimated_dates=list(map(str, estimates)),
        cash=cash,
        uncertain=uncertain,
        local=spline is not None,
    )


def input_key(book):
    from .expiry_review import fingerprint

    fields = ("symbol", "asof", "spot", "dividend", "rows")
    return fingerprint({k: book[k] for k in fields})


def history(book):
    """Show past comparisons only, never attach another day's prices to a book."""
    import json
    from pathlib import Path

    path = Path(__file__).with_name("priority_history.json")
    records = json.loads(path.read_text()) if path.exists() else []
    sessions = {}
    for row in records + book.get("priority_history", []):
        if row.get("symbol") != book["symbol"] or row["asof"] > book["asof"]:
            continue
        if row["asof"] == book["asof"] and row.get("key") != input_key(book):
            continue
        sessions[row["asof"]] = row
    return [sessions[d] for d in sorted(sessions)[-20:]]


def update(book, previous):
    import logging

    if book["symbol"] not in NAMES:
        return
    book["priority_history"] = (previous or {}).get("priority_history", [])
    try:
        rows = history(book)
        if not rows or rows[-1]["asof"] != book["asof"]:
            result = evaluate(book)
            if result["after"] and result["before"]:
                result["key"] = input_key(book)
                rows.append(result)
        book["priority_history"] = rows[-20:]
    except (KeyError, ValueError, RuntimeError, ArithmeticError):
        logging.getLogger(__name__).warning(
            "Holdout unavailable for %s", book["symbol"], exc_info=True
        )
