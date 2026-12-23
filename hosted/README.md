# FoMo on Render

Equity derivatives and Volatility share a Yahoo Finance snapshot for the selected US ticker. The stock price is the regular-session mark and may be delayed. The desk selects up to five expiries near 30, 60, 90, 180 and 365 days. Treasury yields approximate financing rates. Missing dividend yields default to zero with a warning.

## Deploy

1. In the [Render dashboard](https://dashboard.render.com/), choose **New → Blueprint** and connect the FoMo repository.
2. Choose **deploy/render** for the Blueprint branch. Leave the path at `render.yaml`.
3. Confirm a single **Free** Python web service and no database or disk. Select **Deploy Blueprint**.
4. Once the service is live, open the assigned URL and check `/healthz`. It should return `{"ready":true}`.
5. Open Equity derivatives, load NVDA and check the ticker and timestamp. Open Volatility and confirm the same snapshot appears. Select **Use demo** to check the synthetic European call ($5.4313). P&L case 3 should show a $149.17 loss.

If you see a missing Blueprint file, check the selected branch. If startup fails, inspect the first error in the Render build or runtime logs. Free services can take time to wake up.

## Local verification

From the repository root with Python 3.12 in a virtual environment, run

```sh
python -m pip install ".[ui,dev,validation]"
python -m pytest tests src/fomo_ui
python -m ruff check .
python -m hosted.prepare
python -m uvicorn hosted.app:app --port 8000
```

Open http://127.0.0.1:8000. Regenerate the assets after editing the interface.

## Quote quality

Out-of-the-money options use a positive, uncrossed midpoint when the ask is at most 1.6 times the bid. When a side is missing, a labeled last trade up to four days old may be used. Trades and stock marks can be asynchronous. The engine inverts prices using European assumptions and fits SVI when possible. The ticket identifies the nearby strike, expiry and IV source. This is an estimate, especially for American exercise and illiquid contracts.

Snapshots are cached for five minutes on the server and two in the browser. Load market requests a refresh after a one-minute cooldown. Provider limits may prevent retrieval. Missing IVs or rates require manual input. The health check confirms asset readiness only.

## Public boundaries

The build generates the SVI and P&L examples once. Use demo explicitly for synthetic pricing and volatility. All ten P&L cases are synthetic. The public server accepts no uploaded positions. The price query includes its parameters in the request URL.

The service uses one worker, one active calculation and 20,000 paths per simulation with a fixed seed. Overlapping calculations can return HTTP 429. Public inputs are limited to the ranges on the form.

For model comparisons beyond the vanilla tree check or private CSV workflows, use [the local desk](../README.md#run-locally). Keep the local server on the loopback interface.

For the optional browser smoke test, install Playwright in your development environment with `python -m pip install playwright` and `python -m playwright install chromium`. With the demo running, use `python -m hosted.smoke`. You can also pass the deployed site URL as the first argument.

## Troubleshooting a blank volatility field

Open `/market/AMZN?diagnostic=true` on the running service. Repeat the same request after a few seconds if it returns HTTP 202. The report shares the ticket's cached job and contains no raw response bodies, cookies or request URLs.

- Check `listing` for the final Yahoo response seen by yfinance. An empty result with HTTP 200 is distinct from an authorization error or throttling. The desk retries a successful but empty listing once.
- Compare the expiry count with each selected chain's calls, puts and accepted IVs. If the chain lacks an embedded quote, FoMo can use the matching recent USD stock mark.
- Follow `filters` from raw contracts through strike and side selection, premium eligibility and IV inversion. Missing stages have zero observations. Compare `accepted` with `fitted` to isolate calibration issues.
- The trace uses the per-ticker yfinance transport. If that private interface changes, HTTP details may be missing. The report includes the installed yfinance version.

No historical volatility is substituted for missing implied volatility.

For a Yahoo 401 or 403, inspect the final listing event's `reason`. A recognized
cookie or crumb error points to session validation. A feature access denial
points to provider permissions. An unspecified or non-JSON response leaves
the cause unresolved. These labels alone cannot establish IP blocking.

## Verify a deployment

Open the option feed check at `/market-check.html` on
the running service. The page checks AMZN, NVDA and AAPL against the same
snapshot jobs used by the desk. Ready requires accepted IVs and at least five
fitted points per usable expiry with a common log-moneyness interval across
at least two expiries. This tests availability, not fair value accuracy.
The separate `/healthz` probe checks application assets independently of Yahoo.

The hosted market worker serializes Yahoo requests because the library shares
one session. A private temporary cache isolates each process. After a confirmed
cookie or crumb rejection with no usable quotes, the worker discards the paired
anonymous session and cached cookie, then makes one fresh snapshot attempt.
Renewal has a 60-second cooldown across all symbols. There is no FoMo retry on
a rate limit or access denial. The Render build pins yfinance 1.9.0 because
renewal relies on its session internals. Review the integration before upgrading.
A persistent rejection leaves IV unavailable. Check the provider's access
and display permissions before making data available publicly.
