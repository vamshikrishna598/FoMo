# When the pricers agree but the quote differs

These Desk 6.4 captures illustrate a pricing investigation using AMZN. The screens do not establish that the two desks used a synchronized snapshot. Reproducing the calibration requires the original option chain and carry inputs.

## 1. Check the numerical engines

The 31-day, $270 call shows a Black–Scholes value of $10.6896. Binomial differs by $0.0011 and the PDE by −$0.0003. At the displayed spot of $269.62, zero dividend yield, 4.3021% continuously compounded rate, ACT/365 time and rounded IV of 33.18%, the closed form returns $10.6904.

![Valuation and Greeks for the 31-day European call](images/european.webp)

A review flag in this run uses a fixed $0.02 absolute tolerance. Monte Carlo sampling uncertainty can exceed that threshold. The Dupire MC price of $10.7544 differs from the reference by about 1.50 standard errors. That comparison alone cannot rule out discretization bias. Heston MC has its own Fourier reference.

![Numerical methods and model-specific benchmarks](images/comparison.webp)

## 2. Check the quote

The listed contract is American style and the ticket flags a stale, wide market. Holding the rounded ticket inputs fixed and solving the European call equation gives the following indicative values.

| Quote | Price | BSM implied volatility |
|---|---:|---:|
| Bid | $8.2000 | 25.22% |
| Mid | $9.1250 | 28.17% |
| Ask | $10.0500 | 31.13% |

The model sits $0.6396 above the ask. Check timestamps, option side and forward construction before treating the difference as evidence of model bias. The observed forward-ATM smile statistic and the IV of a single listed call use different inputs.

## 3. Check the calendar constraint

The 31-day standalone fit has 0.63 volatility points of RMSE. After calendar refitting, RMSE is 3.56 points and the mean fitted-minus-observed error is +3.17 points across 15 quotes. Earlier fits impose a lower bound on total variance at common log-forward moneyness. A high earlier smile can lift a later fit. Solver behavior and the placement of noisy quotes also matter.

![Observed smile, constrained SVI curve and fit errors](images/smile.webp)

Desk 6.5 reports the earlier expiry and log-moneyness with the largest sampled pre-refit conflict. Review the quotes around that point and compare both fits against bid and ask. A sampled conflict identifies where to investigate. It does not establish the source of the error or certify global absence of arbitrage.

## 4. Check structured-note cash flows

In the separate autocallable example, the coupon PV of $33.1543 and principal PV of $938.2095 total $971.3638, within $0.0001 of the displayed value after rounding. Call probabilities and the probability of reaching maturity sum to 100% before display rounding. Principal loss is a subset of maturity outcomes.

![Single-name autocallable with redemption probabilities and PV split](images/autocall.webp)

## 5. Replay the 6.4 export

![Observed AMZN IV and both fits](images/svi-replay.png)

The December 22 CSV contains 563 observations over 20 expiries. The 9-day $200 put was quoted at $0.01–$0.81, with the next strike at $240. Its midpoint implied 100.73% IV. The 9-day fit lifted the calendar floor at 24 days. That fit subsequently constrained the 31-day smile. Removing only this put from calibration lowered the 31-day RMSE from 3.556 to 0.629 percentage points.

Desk 6.6 screens each outermost quote once when its distance to the next strike exceeds four times the median log-strike gap and its bid is below 10% of the ask. Both criteria must hold. This experimental rule preserves the original quotes and narrows SVI support. It also excluded the 59-day $160 and 332-day $205 and $375 quotes. All 15 observations at 31 days remained. The 24-day error fell from 4.99 to 1.54 points. On the revised support, the adaptive checks detected no calendar or butterfly violations. The nine-day domain shrank, so no claim is made about its excluded wing.

The exported $270 observation is a put. At $269.62 spot, zero dividends and the exported forward, the European call mark changed from $10.7455 to $9.5468. The 6.4 ticket used a slightly different IV. Its stale American call quote is a separate reference.

From the repository root after installation, run the following with your local CSV.

```powershell
python examples/replay_svi.py "FoMo-AMZN-volatility.csv" --days 31 --strike 270
```

The export is excluded from this package. The replay uses its original implied vols and forwards without new network calls. The screen was chosen after reviewing this snapshot. Validate the thresholds independently across dates and names before using them more broadly. To reproduce the previous fit on a fresh engine, call `calibrate_svi(screen_wings=False)`.
