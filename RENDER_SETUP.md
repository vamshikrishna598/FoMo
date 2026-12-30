# FoMo daily pricing on Render

## Activate the existing schedule

1. Put the contents of this bundle at the repository root on **deploy/render** in `vamshikrishna598/FoMo`. Keep the existing `.github/workflows/eod.yml` on **main**. A copy is included for reference. The publisher already checks out deploy/render, runs `python -m hosted.eod`, validates snapshot.json and commits that file to **market-data**. No second schedule is needed.
2. Deploy the updated **deploy/render** branch on the existing Render web service. The build and start commands are in render.yaml. No paid job, API key or persistent disk is required. If using a fork, set FOMO_REPOSITORY to the owner/repository and create the corresponding branches, including an initial market-data/snapshot.json copied from hosted/snapshot.json.
3. To activate immediately, run **FoMo end-of-day snapshots** in GitHub Actions on main. Otherwise the next weekday run will publish. Check the nine result lines in the action log. The service reads the published JSON on demand, with a five-minute server cache and a two-minute browser book cache. Reopen the product or reload the snapshot to see a new publication. Check /api/comparisons for the session date, individual basis labels and refresh status. /healthz only checks built assets.

The existing workflow attempts 09:47, 12:47 and 18:47 New York time on weekdays. It targets the trading session before the most recent NYSE open. This intentional lag accommodates the free option feed. All providers must match that session date. Different venues close at different local times. The bundled fallback is for 2026-12-28. The application can show an older dated snapshot if publication fails. Same-session retries refresh secondary sources and retain better verified results for the identical underlying book. A missing secondary source never imports a mark from a prior date.

## Coverage and model assumptions

The inline card is a separate rolling example. It can change contract every session. A gap is 100 × (model / market − 1). This series is unsuitable as the P&L of a fixed position. Historical examples are displayed separately.

- American. SPY put selected by tenor and proximity to spot. Both sides of its strike are excluded. The neighboring American implied volatilities determine a log-strike interpolation. The target is a bid/ask midpoint.
- European. NSE NIFTY index call from the dated derivatives file, using the nearest quoted call/put pairs at other strikes. 6% INR rate assumption. If the file or peers are missing the AMZN American call is an explicitly labeled exercise proxy.
- Asian. HKEX Tencent 13020 close. Only warrant 13134 supplies IV. The two maturities and strikes differ. Fixed rate and dividend assumptions are shown. Eligibility ends before the peer's first fixing on June 25, 2027. New terms and identifiers are required after that.
- Binary. Kalshi next-session SPX range only when an exact closing-minute quote exists. Otherwise a normalized AMZN vertical uses held-out legs, a finite-width proxy.
- Variance. SPY OTM option strip interpolated to 30 days, compared to the same-date Cboe VIX squared when available. This is a cross-market proxy. No daily OTC swap or variance futures print is claimed.
- Barrier. HKEX Lenovo CBBC 56804 has a possible residual payment. The zero-rebate scenario uses a fixed 45% volatility assumption. Gap withheld. The code and name must both match, and coverage ends before August 27, 2027.
- Basket, autocallable and lookback. Rolling theoretical values only. SPY and MSFT feed the basket. Vanilla inputs do not establish executable exotic prices. When HK coverage is unavailable, Asian and barrier switch to labeled SPY examples.

Daily files are obtained on the publisher. Render reads the GitHub snapshot. The DoltHub book attribution in hosted/DATA-LICENSE.md applies to the adapted stocks and options data. Other sources retain their own terms. Public access does not establish distribution rights. Review the providers' terms before public redistribution. Never log API credentials.

## Local verification with Python 3.12

```sh
python -m pip install ".[ui]" pytest
python -m hosted.prepare
python -m pytest tests/test_market_session.py tests/test_daily.py
python -m hosted.preview review.html
python -m uvicorn hosted.app:app --port 8000
```

To rehearse the publisher, start in a clean checkout and copy hosted/snapshot.json to snapshot.json before running `python -m hosted.eod`. The publisher atomically replaces the root file after validation. It does not publish through Git on its own. The workflow handles publication. The offline preview reads the bundled seed rather than the remote branch. The web application reads the remote branch.
