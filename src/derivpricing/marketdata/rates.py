import io
from urllib.parse import urlencode, urlunparse

import pandas as pd
import requests


def fetch_treasury_yield_curve(
    lookback_days=5,
    *,
    valuation_date=None,
    return_metadata=False,
):
    requested = pd.Timestamp(valuation_date) if valuation_date is not None else None
    if requested is not None and requested.tzinfo is not None:
        requested = requested.tz_convert("UTC").tz_localize(None)
    end_date = (
        requested.normalize()
        if valuation_date is not None
        else pd.Timestamp.today().normalize()
    )
    start_date = end_date - pd.DateOffset(days=lookback_days)

    # Dynamically determine which calendar years span the 2-year window
    years = range(start_date.year, end_date.year + 1)

    dfs = []
    for yr in years:
        query = urlencode({
            "type": "daily_treasury_yield_curve",
            "field_tdr_date_value": str(yr),
            "_format": "csv",
        })
        csv_url = urlunparse((
            "https",
            "home.treasury.gov",
            f"/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{yr}/all",
            "",
            query,
            "",
        ))

        resp = requests.get(csv_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        resp.raise_for_status()

        df_yr = pd.read_csv(io.StringIO(resp.text))
        df_yr.columns = df_yr.columns.str.strip()
        dfs.append(df_yr)

    df = pd.concat(dfs, ignore_index=True)
    df["Date"] = pd.to_datetime(df["Date"])
    df = (
        df.set_index("Date")
        .apply(pd.to_numeric, errors="coerce")
        .sort_index()
        .loc[start_date:end_date]  # Slice strictly to the last 2 years
    )
    df = df * 0.01
    if df.empty:
        raise ValueError("No Treasury curve observation is available before the cutoff")
    metadata = {
        "source": "U.S. Treasury Daily Treasury Par Yield Curve Rates",
        "observation_timestamp": df.index[-1].isoformat(),
        "retrieval_policy": "official Treasury CSV; latest row on or before valuation date",
        "quote_type": "par_yield",
        "currency": "USD",
    }
    return (df, metadata) if return_metadata else df


def fetch_sofr_overnight_anchor(valuation_date=None, *, timeout=15):
    """Fetch one SOFR overnight observation from NY Fed/FRED.

    This is an overnight anchor only, not an OIS discount curve.
    """
    end = pd.Timestamp(valuation_date or pd.Timestamp.today()).normalize().date()
    start = end - pd.DateOffset(days=10)
    query = urlencode({
        "id": "SOFR",
        "cosd": start.isoformat(),
        "coed": end.isoformat(),
    })
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?{query}"
    try:
        response = requests.get(
            url,
            headers={"User-Agent": "derivpricing/0.1"},
            timeout=timeout,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ValueError(f"SOFR source unavailable: {exc}") from exc
    frame = pd.read_csv(io.StringIO(response.text))
    if frame.empty or len(frame.columns) < 2:
        raise ValueError("SOFR observation is unavailable")
    frame.columns = ["date", "rate"]
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["rate"] = pd.to_numeric(frame["rate"], errors="coerce")
    frame = frame.dropna()
    frame = frame[frame["date"].dt.date <= end]
    if frame.empty:
        raise ValueError("SOFR observation is unavailable at the requested cutoff")
    latest = frame.iloc[-1]
    return {
        "rate": float(latest["rate"]) / 100.0,
        "observation_date": str(pd.Timestamp(latest["date"]).date()),
        "quote_type": "secured_overnight_financing_rate",
        "day_count": "ACT/360",
        "source": "Federal Reserve Economic Data (FRED), SOFR series",
        "warning": "Single overnight anchor; not a complete SOFR OIS curve.",
    }