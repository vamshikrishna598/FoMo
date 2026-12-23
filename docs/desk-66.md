# Desk 6.6 | Does screening improve SVI calibration?

The December 22, 2026 exports contain 2,118 quotes across three stocks. The existing screen excludes isolated outer strikes with wide spreads. The rule was developed using earlier AMZN data and held fixed here. These are in-sample fits to one snapshot per name.

| Export and per-expiry results | Excluded quotes | Fitted expiries after screening | Matched quotes | All RMSE off → on | 31-day RMSE off → on |
|---|---:|---:|---:|---:|---:|
| [AMZN](evidence/AMZN-svi.csv) | 2 | 20/20 | 558 | 1.832 → 1.864 | 3.966 → 0.621 |
| [MSFT](evidence/MSFT-svi.csv) | 10 | 19/20 | 931 | 3.022 → 1.051 | 0.954 → 0.950 |
| [AAPL](evidence/AAPL-svi.csv) | 8 | 19/20 | 579 | 1.554 → 1.353 | 1.611 → 2.028 |

RMSE is the square root of mean squared fitted minus observed IV, in volatility points. Each paired comparison uses the same retained quotes at expiries fitted in both runs. The pooled calculation weights each quote equally. All 60 unscreened fits returned parameters. Screening removed 20 quotes and left another 30 outside the comparison after MSFT 1-day and AAPL 38-day fits reached the evaluation limit.

## What still needs investigation

- **Fit quality.** AMZN's 31-day fit improved while its pooled error rose slightly. AAPL showed the reverse. Check the impact of each exclusion on neighboring expiries before changing the rule.
- **Shape checks.** The supported-range checks flagged no calendar violations. Butterfly flags changed from days 8 and 9 to 8 for AMZN, from 1, 17, 24 and 31 to 17 for MSFT, and from 177 to 17 and 177 for AAPL. These checks cover fitted regions only.
- **Local volatility.** The 31-day, 124-step Dupire grid rejected all three screened surfaces for unstable denominators. Only AAPL constructed a grid without screening. Keep the guard in place and investigate the offending maturities before relying on local-volatility prices.

Run from the repository root with your own Volatility Lab exports. The package contains aggregate errors and screenshots. Raw chains are omitted. The replay uses exported IVs and recomputes log-moneyness from strike and forward.

```bash
python examples/compare_svi.py AMZN.csv MSFT.csv AAPL.csv
```

## AMZN pricing and volatility

The $270 strike replay gives 29.5172% IV. Using the displayed $269.62 spot, 4.3021% rate, zero yield and 31/365 years gives about $9.5451 versus $9.5468 on the ticket. The two views lack a shared visible snapshot ID, so the small difference remains unreconciled. The stale, wide American-style quote provides limited evidence about a European price.

![European option ticket and payoff](images/66-pricing.webp)

The 31-day slice has 15 quotes. Its standalone and final RMSE both round to 0.62 points. The excluded strikes were $200 at 9 days and $160 at 59 days.

![Observed quotes and fitted smile](images/66-smile.webp)

The mesh connects expiry rows with different quoted strike ranges. Check the individual slices before interpreting the outer edges.

![SVI surface with observations](images/66-surface.webp)

## Two synthetic control cases

Case 3 attributes −$200.58 to spot and +$51.41 to volatility. These sum to the −$149.17 economic P&L with zero unexplained balance.

![Shapley attribution](images/66-pnl.webp)

Case 24 correctly fails. Two offsetting differences net to zero while gross differences total $68.40.

![Offsetting discrepancies](images/66-ipv.webp)
