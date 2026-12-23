# FoMo Desk 6.11 · Daily desk

Extract into a fresh folder and follow the [setup guide](README.md#run-locally). Run `python start_fomo.py`. Confirm that the terminal verifies Desk 6.11. Use an empty FOMO_DATA_DIR for isolated tests. Keep local data and exported vendor quotes outside the repository.

## Market data and price checks

The Front Office and Middle Office dashboard uses Yahoo Finance for equity and option data in live mode. The last trade timestamp cannot establish bid or ask freshness. Check the Treasury discounting proxy, dividend yield, volatility input and exercise style before comparing marks.

Use the P&L Overview to compare residuals across the three methods. Synthetic case 3 isolates spot and volatility with no time roll. Run [the offline check](examples/explain_call.py) to reproduce it. The flat synthetic rate curve can emit endpoint extrapolation warnings at 30 days.

Hover, focus or tap a question mark for input examples. The barrier ticket starts as a new trade with no prior touch. Check that assumption for existing trades. Unknown history preserves conditional payoffs and withholds fair value if the current state cannot be inferred.

The default surface aligns expiries on a common log-strike relative to forward grid from −0.20 to +0.20. Display interpolation stays inside each fitted slice. Full range shows individual expiry curves and observed wings. Neither view changes calibration or pricing.

## Daily workflow

The seven visible products are European, American, digital, barrier, basket, variance swap and autocallable. They cover common vanilla and specialist equity risks. The broader library keeps Asian, lookback and convertible pricing available for research.

Changing the EQD ticker starts background preparation of the overview, term structure, surface and near-month smile. The first underlying drives multi-name tickets. You can also select a separate volatility ticker. Results are reused within a five-minute window. Refresh to request fresh data. Initial provider latency, serialized model work and rendering still take time.

The ten synthetic demos illustrate spot, volatility, combined moves, weekend decay, skew, correlation, realized variance, execution, partial close and delta hedging. Selection reflects workflow coverage, without a frequency ranking.

Use [trade_book.csv](examples/trade_book.csv) for a new local USD portfolio. Give each trade a unique ID, positive quantity, multiplier and long or short side. Adapt the example strikes and days to available quotes. Run hypothetical spot moves in dollars and IV moves in volatility points. A book alone cannot establish historical P&L.

- Opening Greeks estimates changes from initial sensitivities. Inspect the residual against repricing.
- Full revaluation reprices after each successive change. Factor order affects the allocation.
- Shapley averages marginal changes across factor orders to share interactions.

Compare these alternative explanations separately. Include cash and lifecycle effects once. The method tabs inspect a run. Use the primary method selector for the saved result.

## Equity derivatives

Select an instrument and edit the contract. Open pricing configuration for engine selection. Amounts on the non-European payoff plots are gross long cash flows before premium. The European ticket also shows signed P&L. Asian and basket plots use the final average and basket level. Barrier outcomes depend on the path. The fixed lookback uses the final running extreme. The floating lookback holds the supplied extreme up to the final observation. The autocallable chart separates principal conditional on survival from simulated redemption probabilities. Convertible redemption includes the last coupon. The variance swap uses annualized realized volatility on the horizontal axis.

Compare against a same-date independent mark in the same units. The comparison resets on repricing. The European ticket uses listed American-style quotes as references when available. A fitted quote can also be a model input. An inside-spread result alone cannot establish accuracy. Check the model comparison, sampling uncertainty, calibration support and product terms.

## Volatility

Use Market Overview for spot, implied versus realized volatility and moves. Smile & Skew compares observations against the selected fit. Term Structure compares expiries. Volatility Surface shows the supported mesh and observed quotes. Advanced diagnostics and research remain in the backend.

## Daily P&L

Choose Daily close · CSV for reconciliation. For this file, use one ISO date, one row per unique trade ID and signed USD position totals. Opening and closing values include side and multiplier. Cash is positive for receipts and negative for payments including trade settlements. Supply changes in fair value by factor in dollars, excluding cash. Remove unused factor columns completely. Leave no blank amounts. The file stays on the local desk server during processing. Results can be exported as JSON.

Economic P&L equals closing less opening plus cash. Explained P&L equals the sum of supplied factors plus cash. Gross unexplained is the sum of absolute trade residuals. With no factors, the dashboard leaves attribution unavailable. CSV mode reconciles supplied amounts without revaluing the positions. For independent endpoint valuation, use the historical API with archived market and position snapshots.

## Checks on Linux with Python 3.12
 
- The Python suite passed 367 tests with 241 warnings. Ruff and JavaScript syntax checks passed. The warnings include extrapolation and numerical diagnostics.

- With synthetic data, the browser test switched AMZN to NVDA, revisited six volatility views without additional data requests, exercised three explanations for all ten demos and tested both CSV workflows. The sample scenario with spot up $3 and IV up one point returned $492.23 with zero residual under full repricing. The daily close file returned $90 with $4 gross unexplained.

## Prior baseline checks from 6.9 and earlier

These results describe earlier runs, including the three exported snapshots below.

- All 149 validation catalog checks passed. The checks include internal identities, convergence tests and independent benchmarks. Their strength varies by product.
- The earlier desktop browser exercise used synthetic market data. Ten product tickets returned finite prices with complete terms. Nine European engines returned prices. Missing barrier history and lookback extremes intentionally withhold prices. Enter the actual observation count, conversion ratio and spread where applicable.
- All 18 P&L cases closed arithmetically. Some deliberately contain exceptions. The sum of displayed contributions matched the explained amount in each case.
- A 100-share synthetic call position with a $5 spot increase and a two-point IV increase produced $339.28 by direct repricing, sequential revaluation and Shapley. Opening Greeks estimated $340.91, leaving −$1.63 unexplained. Those are fixture results, not market quotes.
- In a scenario, the UI converts volatility points to decimal IV once. A live market is archived and restored before shocks. The calculation keeps the original market cutoff and rolls contract terms separately from quote overrides. The regression covers an explicit volatility override, an elapsed day and both full-revaluation methods. Historical attribution requires independently archived positions and markets through the API.

## Three exported volatility snapshots

| Ticker | Retained / input | Expiries fitted | 31-day RMSE in vol points | 124-step local PDE minus ticket BSM |
|---|---:|---:|---:|---:|
| AMZN | 558 / 560 | 20 / 20 | 0.62 | −$0.0694 |
| MSFT | 946 / 956 | 20 / 20 | 0.95 | −$0.1830 |
| AAPL | 594 / 602 | 20 / 20 | 1.35 | −$0.0242 |

The CSV replay found zero calendar and butterfly violations on the supported test grids. This does not guarantee behavior outside the grid. The last column comes from the [recorded local-volatility benchmark](docs/evidence/local-68.csv). All three differences exceed $0.02 per share. Flat wings affect many simulated paths. Keep the review flags and read the [comparison methodology](docs/desk-68.md).

## Publication boundary

The three visible workspaces share components with additional backends and historical materials in this archive. Hiding navigation does not restrict API access. Use locally. A public repository limited to three modules requires a separate packaging pass. Check the vendor connection and rendering on the target machine before recording screenshots. No live feed or broker marks were certified.
