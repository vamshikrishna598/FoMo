"""Market-data and surface validation report for the Volatility Lab."""

import numpy as np

from derivpricing.marketdata.quality import historical_data_capability_matrix

from .service import quote_quality_stats


def rejection_detail(row):
    """Keep structured reasons for exports and supply the desk display field."""
    codes = row.get("rejection_reasons") or ()
    if isinstance(codes, str):
        codes = [codes]
    text = ", ".join(str(c).replace("_", " ").lower() for c in codes if c)
    return {"bid": "—", "ask": "—", "contract_symbol": "—", **row,
            "reason": row.get("reason") or text or "Reason unavailable"}


def diagnostics(snapshot):
    quality = quote_quality_stats(snapshot)
    frame = snapshot.vols_df
    capabilities = snapshot.get_volatility_capabilities()
    svi = next(
        row for row in capabilities["sources"] if row["source"] == "SVI"
    )
    checks = (
        snapshot.vol_engine.svi_surface_checks()
        if svi["eligible"]
        else {"butterfly": [], "calendar": [], "unavailable": svi["reason"]}
    )
    raw = quality.get("original") or {}
    clean = quality.get("clean") or {}
    detailed = getattr(snapshot, "quote_funnel", None) or {}
    funnel = list(detailed.get("stages") or [
        {"stage": "Downloaded", "count": raw.get("rows", 0)},
        {
            "stage": "Positive ordered quotes",
            "count": raw.get("positive_well_ordered_quotes", 0),
        },
        {"stage": "Accepted for calibration", "count": clean.get("rows", 0)},
    ])
    funnel.extend(
        [
            {
                "stage": "Forward OTM selected",
                "count": detailed.get("volatility", {}).get(
                    "forward_otm_selected", 0
                ),
            },
            {
                "stage": "Retained IV observations",
                "count": int(len(frame)),
            },
            {
                "stage": "SVI eligible observations",
                "count": capabilities["svi_eligible_observations"],
            },
        ]
    )
    return {
        "market_quality": quality,
        "funnel": funnel,
        "quote_funnel": detailed,
        "rejected_quotes": [
            rejection_detail(row) for row in detailed.get("rejections") or _rejected(snapshot)
        ],
        "surface_checks": checks,
        "arbitrage": {
            "calendar_violations": len(checks.get("calendar", [])),
            "butterfly_violations": len(checks.get("butterfly", [])),
            "message": (
                "No violations detected on the tested calibrated grid."
                if not checks.get("calendar") and not checks.get("butterfly")
                else "Violations detected on the tested grid; inspect affected slices."
            ),
        },
        "observations": int(len(frame)),
        "expiries": int(frame.days.nunique()),
        "volatility_capabilities": capabilities,
        "historical_data_capabilities": historical_data_capability_matrix(),
    }


def _rejected(snapshot):
    raw = getattr(snapshot, "raw_option_chain", None)
    if raw is None or not hasattr(snapshot, "option_chain"):
        return []
    rows = []
    for row in raw.itertuples():
        reason = []
        bid = getattr(row, "bid", np.nan)
        ask = getattr(row, "ask", np.nan)
        strike = getattr(row, "strike", np.nan)
        if not np.isfinite(bid) or bid <= 0:
            reason.append("missing or zero bid")
        if not np.isfinite(ask) or ask <= bid:
            reason.append("crossed or locked market")
        if not np.isfinite(strike) or strike <= 0:
            reason.append("invalid strike")
        if reason:
            rows.append(
                {
                    "contract_symbol": str(
                        getattr(row, "contract_symbol", getattr(row, "contractSymbol", ""))
                    ),
                    "strike": float(strike) if np.isfinite(strike) else None,
                    "expiry": str(getattr(row, "expiry", "")),
                    "bid": float(bid) if np.isfinite(bid) else None,
                    "ask": float(ask) if np.isfinite(ask) else None,
                    "reason": ", ".join(reason),
                }
            )
    return rows
