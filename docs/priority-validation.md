# AAPL, AMZN and SPY expiry validation

## Reading the comparison

Volatility → Market overview or Term structure shows up to 20 dated sessions per symbol. The second-longest expiry is excluded before fitting. Eligibility requires a positive, two-sided midpoint with spread at most 50% of premium. Compare only contracts in both models' supported domains. Report the denominator, especially when an expiry has sparse wing coverage. The underlying observations are DoltHub option bid/ask midpoints with same-day stock closes and Treasury proxy rates. No execution prices or synchronized trade times are inferred.

The baseline is the previous SVI expiry model, including its single-date event assumption when available. The live ticket, Heston and continuous Dupire defaults are unchanged. This is a development study, with repeated contracts across dates. Prior results informed the choice of methods. Excluded expiries are useful checks but do not constitute an unseen prospective test.

## Event timing

For AAPL and AMZN, blend variance clocks fitted on the adjacent smiles. Allow background variance to continue at either endpoint rate, averaging the two estimates of the incremental event variance. One interpolation weight applies across strikes. Use the calendar dates available for the session, with a one-hour after-close convention. If the test expiry separates two possible dates, show ordinary SVI and an uncertainty flag. Do not choose the date that minimized target errors.

- Before Dec 28 use 52 and 53 weeks from the year-earlier results dates for [Apple](https://www.apple.com/newsroom/2026/01/apple-reports-first-quarter-results/) and [Amazon](https://ir.aboutamazon.com/news-release/news-release-details/2026/Amazon-com-to-Webcast-Fourth-Quarter-2025-Financial-Results-Conference-Call/default.aspx). These are modeling assumptions.
- From Dec 28 use the [Dec 26 calendar estimates](https://www.simianx.ai/stories/magnificent-7-earnings-dates-results-tracker). AAPL has Jan 28 and Feb 4 scenarios. AMZN has Feb 4. No issuer confirmation is assumed. Update dated inputs for later reporting cycles.

## SPY

Re-invert peer marks with American exercise, then value targets using the same exercise convention. The escrowed CRR model applies a cash drop on ex-date and uses a European control for lattice error. For the December 18 ex-date use the [prior September amount](https://stockanalysis.com/etf/spy/dividend/) of $1.88883 as an estimate. The [State Street schedule](https://www.ssga.com/library-content/products/fund-data/etfs/us/distribution/SPDR_Dividend_Distribution_Schedule.pdf) lists a January payment for the December distribution. No additional January exercise adjustment is due for that payment. This window assumes no special distribution. Supply a new dated schedule before using subsequent distribution cycles.

On adjacent American IV slices try natural cubic splines in log-forward moneyness with successively stronger smoothing. Select the first passing total-variance ordering and density screens using training curves only. Test the common interval on 1,001 points plus knots, 21 blend fractions and the requested maturity. If screening fails, try screened SVI. These sampled checks do not guarantee arbitrage absence everywhere. A 24-case independent QuantLib escrowed finite-difference comparison gave a maximum absolute difference under $0.009 per share.

## Reproduction

Run `python -m benchmarks.priority_replay path/to/book1.json path/to/book2.json` with the existing dated book schema. Use `python -m pytest tests/unit/test_priority.py -s` with the validation extra for QuantLib checks. The historical collector uses the exchange calendar, public DoltHub feeds and official Treasury data. The existing EOD publisher stores rolling summaries outside the web request. Current-date records require an exact input fingerprint. The archive excludes later dates when an earlier session is opened.

## December 30 snapshot results

Most recent 20 **scorable** sessions per symbol. Exclude dates without an independent training bracket. The clock allocates excess variance only to announcements inside the fitted interval. If the test expiry falls between conflicting date estimates, revert to ordinary interpolation. The timing and smoothing changes were developed on these books. A prospective test is still required.

| Symbol | Window ending Dec 30 | Priced / eligible | Mean absolute percentage error before → after | Inside spread | Below 5% | Both on same quote | Days with at least two passing both |
|---|---|---:|---:|---:|---:|---:|---:|
| AAPL | Nov 27 onward | 248 / 301 | 6.40% → 4.14% | 207 | 179 | 167 | 20/20 |
| AMZN | Dec 1 onward | 270 / 353 | 13.09% → 3.92% | 214 | 198 | 176 | 20/20 |
| SPY | Dec 2 onward | 382 / 425 | 4.84% → 2.43% | 151 | 343 | 148 | 20/20 |

On Dec 2 and 9 AAPL lacked enough usable strikes on the short side, while Dec 8 only had two tenors. On Dec 2 an AMZN training slice did not converge. No missing price is counted as a match. Older valid observations remain available for the point-in-time view. [Dated records](../hosted/priority_history.json) contain the counts and unrounded error sums.

The seven newer sessions come from dated commits on market-data through da5baa6. [Dec 2–18 backfill](https://github.com/vamshikrishna598/FoMo/actions/runs/53017587069) and [additional AAPL and AMZN history](https://github.com/vamshikrishna598/FoMo/actions/runs/53019842031) used the existing public feeds. Filtered options and stock data from post-no-preference via DoltHub are [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). No quotes were taken from Yahoo Finance.
