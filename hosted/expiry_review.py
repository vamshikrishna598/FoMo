"""Whole-expiry validation from EOD midpoints. Run in the publisher, never on a web request."""

import logging
from datetime import date

import numpy as np
import pandas as pd

from derivpricing.analytics.implied_vol import volEngine
from derivpricing.models.black_scholes import BlackScholesModel

from .event_calendar import ESTIMATES, SOURCE, event_day

LOG = logging.getLogger(__name__)


def score(errors, hits):
    if not errors:
        return None
    return dict(
        priced=len(errors), inside=int(hits), rmse=float(np.sqrt(np.mean(np.square(errors))))
    )


def review(book, *, baseline=False, include_heston=True):
    df = pd.DataFrame(book["rows"]).drop(columns=["fit", "svi"], errors="ignore")
    df = df.sort_values(["days", "strike"])
    tenors = sorted(df.days.unique())
    if len(tenors) < 3:
        raise ValueError("Need at least three expiries")
    day = int(tenors[-2])
    target = df[
        (df.days == day)
        & (df.bid > 0)
        & (df.ask >= df.bid)
        & ((df.ask - df.bid) <= 0.5 * df.premium)
    ]
    if target.empty:
        raise ValueError("No eligible targets")
    event = event_day(book["symbol"], date.fromisoformat(book["asof"]))
    if event is not None and not tenors[0] < event <= tenors[-1]:
        event = None
    report = dict(days=day, expiry=target.expiry.iloc[0], eligible=len(target), models={})
    if event is not None:
        report.update(estimate=ESTIMATES[book["symbol"]], source=SOURCE)
    a = volEngine.__new__(volEngine)
    a.spot = book["spot"]
    a.vols_df = df[df.days != day].copy()
    try:
        a.calibrate_svi()
        checks = a.svi_surface_checks()
        if any(checks.values()):
            raise ValueError("Unsafe SVI training surface")
        for label, when in [("SVI", None), ("SVI event", event)]:
            if label == "SVI event" and when is None:
                continue
            errors = []
            hits = 0
            for r in target.itertuples():
                v = a.get_svi_iv(day, r.strike, 0, event_day=when)
                if v is None:
                    continue
                model = BlackScholesModel(
                    a.spot, r.strike, r.rate, v, day / 365, dividend_yield=book["dividend"]
                )
                price = model.BSM_call() if r.option_type == "call" else model.BSM_put()
                hits += int(r.bid <= price <= r.ask)
                errors.append(100 * (v - r.iv_mid))
            report["models"][label] = score(errors, hits)
    except (ValueError, ArithmeticError, RuntimeError) as exc:
        report["svi_error"] = str(exc)
    if not include_heston:
        return report
    df = df.assign(rate_cc=df.rate, mid=df.premium, dividend_yield=book["dividend"])
    for old in [True, False] if baseline else [False]:
        a = volEngine.__new__(volEngine)
        a.spot = book["spot"]
        a.vols_df = df
        when = None if old else event
        label = "Heston" if old else ("Heston event" if when else "Heston regularized")
        try:
            a.calibrate_heston(
                holdout_day=day,
                start=dict(v0=0.05, kappa=2, theta=0.06, xi=0.5, rho=-0.5),
                event_day=when,
                regularization=0 if old else 0.25,
            )
            hold = a.heston_fit[a.heston_fit["sample"] == "holdout"]
            result = score(hold.error_vol_pts.tolist(), hold.inside.sum())
            result["bounds"] = a.heston_checks["at_bound"]
            report["models"][label] = result
        except (ValueError, ArithmeticError, RuntimeError) as exc:
            report[label + "_error"] = str(exc)
    return report


def attach(book):
    # Failure of a comparison must never replace a usable dated snapshot.
    book.pop("expiry_review", None)
    try:
        book["expiry_review"] = review(book)
    except (ValueError, KeyError, ArithmeticError, RuntimeError):
        LOG.warning("Expiry comparison unavailable for %s", book.get("symbol"), exc_info=True)


def fingerprint(book):
    """Bind a precomputed comparison to the full original book."""
    import hashlib
    import json

    return hashlib.sha256(
        json.dumps(book, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def archived(book):
    import json
    from pathlib import Path

    path = Path(__file__).with_name("expiry_archive.json")
    if not path.exists():
        return None
    return json.loads(path.read_text()).get(fingerprint(book))
