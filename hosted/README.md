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

## Binary comparisons

The existing hosted.eod publisher computes both SPX closing intervals
[7,375, 7,400) and [7,400, 7,425) for the snapshot date. No additional schedule,
broker credentials, API keys or persistent Render disk are required. Keep the
snapshot builder and web assets on the same release. The builder needs
exchange-calendars as in the existing snapshot setup.

The opening estimate fits the prior SPXW smile from eight public ChartExchange
contract references and adjusts it with the dated SPX open from Investing.com
and the ratio of the Cboe VIX1D open to its prior session close. At the
prior close the volatility index has rolled to the target expiry. This proxy
preserves the fitted ATM-to-index basis while scaling total standard deviation
at fixed standardized log-moneyness. Short-session time is already reflected
in the same-expiry premiums. VIX1D blends maturities at the open, so changes
in that basis remain a source of error. The model may add up to three
observed strikes on each unsupported wing, 25 points apart. It rejects
extrapolation. The 09:30 replication is a separate diagnostic, never an input.
The opening forecast is reconstructed after the session and remains
fixed across the window. The dashboard omits it if a required input is missing,
the fit fails or the range falls outside the supported strikes.

Each Kalshi range trade between 09:30 inclusive and 10:00 exclusive New York
time is matched to the last completed one-minute threshold books. The price of
the lower YES less the upper YES replicates the interval. Reported replication
and trade VWAP share the same fills and size weights. Target quotes are used
only for the spread check, which requires coverage of every matched fill.
A wide spread means the half-width exceeds 3% of midpoint. The two signed
gaps use the matched trade VWAP as denominator. Fees are excluded.

Same-day retries can recover a missing estimate or book. Missing contracts stay
visible and are never replaced by another expiry or an archived price.

### Trade-time comparison

The existing snapshot job reads the rolling five-session .INX minute series from
[Sina Finance](https://stock.finance.sina.com.cn/usstock/quotes/.INX.html)
once per replay. It is an unofficial, limited-history feed. No credentials,
additional scheduler, persistent storage or new dependencies are needed.
The quote for the minute labelled 09:34 enters at 09:35 New York time.
The first minute uses the published open. Missing minutes are skipped.

Each execution uses its exact remaining seconds to the scheduled close.
The opening smile's annualized volatility stays fixed at standardized
log-moneyness. Total standard deviation scales with the square root of
remaining session time. This is a historical reconstruction with delayed
data, without intraday volatility updates or an assumption of tick execution.
Trade-time model and VWAP use the same sizes and fills, even if a threshold
book is missing. Opening and synthetic comparisons retain the original
threshold-matched sample. matchedModel is available for like-for-like audits.
The frozen December aggregates use the archived SPXW inputs and the minute
feed retrieved on December 30. Dates that roll off cannot be re-fetched from
that feed. Verify data rights before external redistribution.

### Smile dynamics study

The binary tab displays four alternatives on a common set of fills. The
existing normalized-moneyness mark remains the default. Sticky strike retains
the opening volatility at each absolute strike. Sticky delta solves for the
opening strike with the same Black forward delta, including the derivative
of that mapping in the digital payoff. Both use actual calendar time for
carry and discounting.

Linear variance spends an equal share per second. The empirical profile uses
[Sina .INX five-minute bars](https://stock.finance.sina.com.cn/usstock/api/json.php/US_MinKService.getMinK?symbol=.INX&type=5)
from the eight most recent complete 78-bar sessions strictly before valuation.
Each session's squared intraday log returns are normalized to sum to one
and averaged with equal session weights. The cumulative profile is interpolated
in fractional session time, including an approximation for early closes.
This estimates the timing of realized variance, not observed intraday implied
volatility. Both schedules start with the same initial total variance.
No target prices enter the fit.

Missing history or an unsupported boundary suppresses the four-way comparison
for the affected sample. The existing price and trade data remain available.
The frozen five-session comparison stores aggregate prices and training dates.
Rebuilding those aggregates requires the original rolling windows. No new
credentials, persistent services, or Python packages are required.

### Binary density comparison

The experimental panel uses the same prior SPXW marks, parity forward,
opening volatility ratio, sticky strikes and historical variance clock as the
quadratic comparison. Fit two positive lognormal components to premiums with
a common weighted forward. Infer the smile slope and curvature from the call
derivatives. After moving the smile, check density and tail probabilities every
0.5 index points across each interval. Reject failing rows. These local checks
do not guarantee global convexity after transport. Price by discounting the
difference of the two endpoint tail probabilities.

density_holdout.json contains six additional ChartExchange SPXW prior-session
closing marks per expiry (offset from spx_marks.json center, puts below and
calls above, retrieved via spx_smile.quote_url and prior_mark). These strikes
were used for model selection only. Run tests/test_range_density.py to reproduce
the held-out pricing comparison. The five dates are a development sample.
Kalshi quotes and fills never enter the fit. Spread comparisons weight only
fills with a two-sided preceding completed minute. These quotes can be stale.
The replay has no simultaneous intraday SPXW surface. Dec 30 uses archived
opening inputs. The mixture remains a diagnostic alongside the existing model.

### Executed autocallable and basket references

The existing scheduled hosted.eod publisher adds tradeStudy to the basket and
autocallable cards. The independent ticket examples remain separate. Render
serves saved results and requires no market credentials or additional process.
Each optional collector has a separate timeout. A failed refresh preserves
previous verified rows with their original dates. Historical matches never
count toward a newer session. The prepared site contains a labelled archive
for snapshots predating these fields. The browser displays model minus trade
divided by trade, with internal thresholds of 2% and 3% respectively. No
synchronous target bid or ask is assumed.

* Milan uses the local session date, independent of the previous US close.
  Both UniCredit Stellantis notes reference 2.991, monthly memory coupons,
  a 95% call from March 18 and a maturity-only barrier. The two notes share
  the same assumed observation calendar and a seven-day payment lag. Use
  EuroTLX trade time and size, and a strictly earlier Borsa Italiana stock
  print no more than five minutes old. Calibrate to prior US STLA 3-dollar
  options (nearest integer strike as spot moves), or flag a fallback to
  60-session realized Milan volatility. Rates use prior 12-month Euribor.
  No dividends, issuer spread or currency adjustment. Withhold on observation
  dates, possible calls, incomplete fixing history and after maturity.
* US uses the snapshot date, FRED DJIA, physical Dow components from the
  Dec 29 2026 DIA holdings and a divisor guard. Review the component list
  and divisor after rebalances. Use the monthly DJX expiry at least ten
  days out, nearest five-point strike for the call, five lower for the put.
  ChartExchange last sales require the exact OPRA code, date and volume.
  Fit separate DoltHub component and DIA mids with American trees. Use
  Stock Analysis adjusted histories (close if absent), 60 daily returns and
  State Street index yield. Flag nearby expiries, wide DIA markets, low
  volume and missing component IVs. Withhold if fewer than 25 IV pairs
  or no DIA pair. Scale correlations toward independence or perfect
  correlation to match the DIA instantaneous variance, then price with
  32 batches of 40,000 paths. Time of the last trade is unknown.
* Trade prices enter only in the final comparison. These are public,
  delayed sources with changing coverage. The hosted API exposes the
  extra results under rows.<product>.tradeStudy in /api/comparisons.
