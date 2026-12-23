[FoMo](../../../README.md) / [Equity desk](../README.md)

# European call

A European call gives the buyer the right to buy a stock at an agreed price, called the strike, on the expiry date. If the stock finishes above the strike, the buyer receives the difference in value. Otherwise the call expires worthless.

## Inputs and assumptions

The contract specifies the strike and expiry. To value it today, FoMo also needs the stock price, interest rate, dividend yield and annualized volatility. For the benchmark below, the stock trades at 264.38 USD, the strike is 265 USD and 30 days remain. We use a continuous rate of 4.31%, no dividends and a fixed 30% volatility.

## How FoMo prices the call

Because the holder can exercise only at expiry, we need the distribution of the final stock price. Black–Scholes–Merton gives the discounted expected payoff directly when volatility, the rate and dividend yield are constant.

$$
C=S_0e^{-qT}\Phi(d_1)-Ke^{-rT}\Phi(d_2)
$$

Here $S_0$ is spot, $K$ is the strike, $r$ is the rate, $q$ is the yield and $\Phi$ is the standard normal cumulative distribution function. With $T=30/365$ and $\sigma=0.30$, we calculate $d_1=[\ln(S_0/K)+(r-q+\sigma^2/2)T]/(\sigma\sqrt{T})$ and $d_2=d_1-\sigma\sqrt{T}$.

The call is worth **9.222590 USD per share**. Its immediate payoff would be zero. The gap between the curves on the left shows the value of the time remaining at today’s spot. The right panel shows how closely two numerical methods reproduce the formula.

![Call value, expiry payoff and convergence against the analytic price](../../images/plots/european.png)

## Validation against QuantLib

QuantLib’s analytic European engine and FoMo both returned **9.222590245 USD** with identical inputs. Feeding QuantLib’s price back into FoMo’s IV solver recovered **30.0000%**. This checks the calculation in both directions.

| Engine | Price per share (USD) | Absolute gap to QuantLib (USD) |
|---|---:|---:|
| Black–Scholes–Merton | 9.222590 | < 0.000001 |
| Binomial tree, 800 steps | 9.225113 | 0.002523 |
| Finite differences, 800 time steps | 9.222583 | 0.000007 |

The tree was closer at 100 steps than at 800 because the strike’s position relative to nearby nodes changes with the grid. The finite-difference solver used twice as many space steps as time steps.

## Using a fitted volatility

For a strike without a quote, FoMo can read IV from the [SVI surface](../../volatility/README.md) and pass it into the same formula. In that separate synthetic example, the 90-day call struck at 102.7776 USD uses **25.1192%** fitted IV. Its price is **4.0774 USD**, about 4.2 cents below the price from the original IV. This is how a small surface error reaches the desk’s mark.

If the holder can exercise early, use the [American model](../american/README.md) before comparing with a listed quote.

## Reproduce both prices

```python
from derivpricing.instruments.equity import EuropeanOption

call = EuropeanOption(265, 30, "call")
price = call.price_bsm(spot=264.38, rate=0.0431, vol=0.30)
print(f"{price:.6f}")  # 9.222590

from examples.surface_check import fit_surface

surface, quotes = fit_surface()
row = quotes.query("days == 90 and held_out and log_moneyness > 0").iloc[0]
iv = surface.get_svi_iv(90, row.strike)
call = EuropeanOption(row.strike, 90, "call")
print(round(call.price_bsm(100, 0.03, iv), 4))  # 4.0774
```

Run `python examples/matched_checks.py` for the [QuantLib comparison](../../../examples/matched_checks.py).

[Pricing code](../../../src/derivpricing/instruments/equity/EuropeanOption.py) · [Validation tests](../../../src/derivpricing/validation/european_options.py) · [Plot and grid settings](../../../examples/guide_plots.py)
