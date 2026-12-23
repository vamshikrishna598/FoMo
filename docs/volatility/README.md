[FoMo](../../README.md) / Volatility

# Fitting a volatility surface

A volatility surface gives an implied volatility (IV) for each strike and expiry. IV is the volatility that makes an option pricing formula reproduce a quoted price. When a strike has no reliable quote, the surface lets the desk estimate its IV from nearby options.

## Inputs and assumptions

Start with spot, rates, dividends and option quotes by strike and expiry. In this example the stock trades at 100 USD, the rate is 3% and dividends are zero. We use 25 synthetic IVs at each of five expiries from 30 to 180 days. We set aside every other strike to test the fit.

## From quotes to a fitted surface

For a quoted option, FoMo solves for the IV that matches its price. Here we already know the synthetic IVs, so we can test that solver separately and fit the surface directly to the 65 retained IVs.

A single volatility misses the different prices investors pay for downside and upside protection. Stochastic Volatility Inspired (SVI) lets each side of the curve have a different slope. FoMo fits total variance $w$ against log-moneyness $k$ for each expiry. The forward $F_T$ puts strikes on a common scale.

With $k=\ln(K/F_T)$ and $w=\sigma_{IV}^2T$, the fitted curve is

$$
w(k)=a+b\left[\rho(k-m)+\sqrt{(k-m)^2+\sigma^2}\right].
$$

For a requested strike, FoMo evaluates the curve and converts variance back to IV using $\sqrt{w/T}$. Between expiries it interpolates total variance at the same log-moneyness. The dashed line marks the 90-day curve. Hollow circles show the quotes left out of the fit.

![Surface and 90-day SVI smile](../images/plots/surface.png)

## From IV to a price

Take the held-out 90-day strike of 102.7776 USD. The fitted IV is **25.1192%**. Passing it to the [European call formula](../equity/european/README.md) gives **4.0774 USD** per share. The original 25.3325% IV gives 4.1195 USD. The lower fitted volatility explains the 4.2-cent shortfall.

## Validation

QuantLib generated 125 European option prices from known IVs. FoMo inverted each price using Newton’s method with a bisection fallback. The largest IV difference was below **one millionth of a volatility point**. That checks the price-to-IV conversion.

To check the surface, FoMo repriced all 125 options with fitted IVs. The table compares fitted IVs with the original inputs and FoMo prices with the QuantLib prices. Both columns report root mean square error.

| Sample | Quotes | IV error (vol points) | Price error (USD/share) |
|---|---:|---:|---:|
| Used for fitting | 65 | 0.1341 | 0.0214 |
| Held out | 60 | 0.1221 | 0.0212 |

The held-out pricing error was about **2.1 cents per share**. No calendar or butterfly violations appeared on the tested grid. Every test strike sits inside a smile with a known expiry. Sparse wings, a missing expiry or a jump around earnings can make the same interpolation unreliable.

## Reproduce the check

From the repository root, run the [reference comparison](../../examples/matched_checks.py) with `python examples/matched_checks.py`. To inspect the held-out IVs directly, use

```python
from examples.surface_check import fit_surface

model, quotes = fit_surface()
errors = quotes.loc[quotes.held_out, "error_pts"]
print(round((errors.pow(2).mean()) ** 0.5, 4))  # 0.1221 vol points
print(model.svi_surface_checks())
```

[IV solver](../../src/derivpricing/analytics/implied_vol.py) · [Calibration checks](../evidence/09_SVI_DIAGNOSTICS.md) · [Dupire](../evidence/08_LOCAL_VOL_PDE.md) · [Heston](../evidence/07_HESTON_CONVERGENCE.md) · [SVI paper](https://arxiv.org/abs/1204.0646) · [Plot code](../../examples/guide_plots.py)
