[FoMo](../../README.md) / Equity desk

# Choosing a pricing model

Start with the contract. A European call needs only the terminal price. An American put needs an exercise decision before maturity. An autocallable needs the sequence of observations and a record of coupons still owed. Those differences determine which engine FoMo uses.

## From contract terms to a price

Read the payoff first, then identify the dates and observations that matter. Combine those terms with spot, rates, dividends and volatility. For a European call, the [volatility surface](../volatility/README.md) supplies an IV for the strike and expiry. The pricing formula converts that IV into a value per share.

The examples also use fixed volatility inputs to isolate the pricing calculation. For baskets and autocallables, each stock has its own volatility and the simulation needs a correlation assumption.

## Model choice and validation

| Contract | Preferred method | How the example is checked |
|---|---|---|
| [European call](european/README.md) | Black–Scholes–Merton | QuantLib price and recovered IV |
| [American put](american/README.md) | Binomial tree | QuantLib finite differences |
| [Digital call](digital/README.md) | Discounted exercise probability | QuantLib cash-or-nothing price |
| [Barrier](barrier/README.md) | Continuous barrier formula | QuantLib and in-out parity |
| [Asian](asian/README.md) | Monte Carlo with geometric control | Numerical integration and QuantLib control |
| [Lookback](lookback/README.md) | Continuous maximum formula | QuantLib and bridge simulation |
| [Basket](basket/README.md) | Correlated Monte Carlo | Conditional numerical integration |
| [Variance swap](variance_swap/README.md) | Synthetic option strip | Flat variance and discounted price |
| [Autocallable](autocallable/README.md) | Correlated path simulation | Cash-flow replay and a second seed |
| [Convertible bond](convertible_bond/README.md) | Split-value tree | Debt floor, conversion and grid refinement |

## What a price match tells you

Take a knock-out call and the knock-in with identical terms. One of the two pays the vanilla payoff on every path. In this example their prices of 5.191184 and 0.240097 USD add to the vanilla price of 5.431281 USD.

![Knock-in and knock-out values compared with the vanilla call](../images/plots/barrier.png)

That equality checks the payoff logic. QuantLib also confirms the knock-out price under continuous monitoring. Neither check tells you whether a real contract monitors only at the close. Confirm the term sheet before comparing a model with a market quote.

## Run the comparisons

Install the [project extras](../../README.md#run-locally), then run `python examples/matched_checks.py`. The [script](../../examples/matched_checks.py) uses synthetic inputs, continuous rates and ACT/365. The published comparisons used QuantLib 1.44.1. A three-standard-error threshold is a sampling check for the simulated examples.

Seven products are available on the dashboard. Asian, lookback and convertible examples run directly in Python.

[Model selection](../../src/fomo_ui/model_registry.py) · [Contract source](../../src/derivpricing/instruments/equity/) · [Test methodology](../../src/derivpricing/validation/README.md)
