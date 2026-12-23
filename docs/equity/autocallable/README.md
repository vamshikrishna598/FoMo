[FoMo](../../../README.md) / [Equity desk](../README.md)

# Worst-of autocallable

A worst-of autocallable is a note whose payments depend on the weakest stock in a group. A recovery can release missed coupons or repay the note early. A deep loss at maturity can reduce the principal returned.

## Inputs and assumptions

The note starts at 1,000 USD. Both stocks start at 100, with fixed annual volatilities of 20% and 30%, correlation of 0.5, a 4% rate and no dividends. The terms specify a 2% coupon, an 80% coupon threshold, a 100% early redemption threshold and 60% protection at maturity.

## How FoMo tracks payments

The order of observations determines the cash flows, so FoMo uses correlated Monte Carlo paths. On days 90, 180, 270 and 365, it checks the worse return against the coupon threshold. Missed coupons accumulate until the stock pair qualifies. Early redemption ends the path. For surviving notes, the final observation determines principal repayment.

$$
W_i=\min_j(S_{j,t_i}/S_{j,0}),\qquad PV=\mathbb{E}^Q\left[\sum_i D_i(C_i+R_i)\right]
$$

FoMo discounts each payment to today and averages across 100,000 paths. **47.04%** of the notes reached maturity.

![Unconditional early redemption probabilities and share reaching maturity](../../images/plots/autocallable.png)

## Validation

The first run gives **995.485533 USD**. A fresh seed and 500,000 paths give **995.686599 USD**. The 0.20 USD difference is below one combined standard error. A separate path checks coupon memory. When the worst stock moves from 75% to 100%, the note pays 40 USD of coupons and 1,000 USD of principal on day 180, then stops.

The second run checks sampling stability within the same model. A joint crash, changing correlation or a continuously monitored protection barrier can materially alter the loss distribution.

## Reproduce the price

```python
from derivpricing.instruments.equity import Autocallable

trade = Autocallable((100, 100), (90, 180, 270, 365), 0.02)
value = trade.price([100, 100], 0.04, [0.2, 0.3], [[1, 0.5], [0.5, 1]], seed=42)
print(round(value, 6))
```

Run `python examples/matched_checks.py` for the [reference comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/autocallable.py) · [Validation code](../../../src/derivpricing/validation/autocallable.py) · [Research notes](../../../src/derivpricing/validation/docs/autocallable.md) · [Plot code](../../../examples/guide_plots.py)
