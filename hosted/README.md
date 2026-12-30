# FoMo on Render · historical option snapshots

The public desk covers AMZN, NVDA, AAPL, MSFT, META, TSLA and SPY. The displayed
close is the valuation date. No login, market API key or persistent Render disk
is required. Instrument comparisons use dated public observations. See RENDER_SETUP.md.

## Sources and reuse

[post-no-preference/options](https://www.dolthub.com/repositories/post-no-preference/options)
and [post-no-preference/stocks](https://www.dolthub.com/repositories/post-no-preference/stocks)
supply the option bids, asks and same-date stock closes. The publisher labels
the compilation CC BY-SA 4.0. FoMo filters these tables and adds calculated
IVs and fitted values. The adapted DoltHub book is shared under
[CC BY-SA 4.0](DATA-LICENSE.md), separately from the code. The publisher covers
selected strikes and expiries. Check upstream permissions before wider redistribution.

## How prices are calculated

FoMo selects out-of-the-money calls and puts within 25% of spot and keeps
positive two-sided prices with ask no greater than 1.6 times bid. It inverts
midpoints under European assumptions, fits SVI and uses the nearest supported
strike and expiry in the ticket. Discount rates use the latest US Treasury
curve on or before the valuation date. Dividend yields default to zero.
Listed contracts can have early exercise rights. Wide markets, dividends and
sparse coverage affect the fit. The snapshot does not establish an executable
price. Long-dated products may require manual volatility. P&L examples are synthetic.

## Publication

The workflow on main runs at 09:47, 12:47 and 18:47 New York time on weekdays.
It targets the session preceding the most recent NYSE opening. Late data
and market holidays are expected. Repeated runs retry optional daily comparisons for the same date.
The workflow checks out deploy/render for the builder and market-data for
the output. Only a complete snapshot advances the data branch. Failed updates
leave the existing data in place. Use Actions → FoMo end-of-day snapshots →
Run workflow to retry. The repository must allow Actions to write to market-data.
Scheduled workflows on inactive public repositories can be disabled after 60 days.

Render loads the market-data branch on demand and caches the result for five
minutes. If the source is unreachable, it keeps the validated in-memory copy,
or the bundled historical sample on a cold start. Check the displayed date.
No redeploy is needed for a new snapshot.

## Verify

Open /api/comparisons to inspect the dated product cards. For a single symbol use
/market/SPY?diagnostic=true. The /healthz endpoint only checks asset availability.
For local testing use Python 3.12 from the root of this branch.

```sh
python -m pip install ".[ui,dev]" "exchange-calendars==4.13.4"
python -m hosted.prepare
python -m pytest tests/test_market_session.py tests/test_daily.py
python -m uvicorn hosted.app:app --port 8000
```

To build a new snapshot in the current directory run `python -m hosted.eod`.
