# Market Data, Discount and Dividend Curves

## Aim

FoMo uses `MarketSnapshot` as the single market-input object for spot,
discounting, dividends, forwards and volatility calibration. This module
preserves vendor observations, converts U.S. Treasury par-yield proxies into a
reusable discount curve, and separates announced, projected and manually
supplied cash dividends.

## Data sources

- Spot and option quotes: Yahoo Finance/yfinance vendor responses.
- Rate quotes: official U.S. Treasury Daily Treasury Par Yield Curve Rates.
- Optional overnight anchor: Federal Reserve Bank of New York SOFR series as
  distributed by FRED.

The Treasury curve is explicitly a **discounting proxy**, not an OIS curve.
SOFR is a single overnight observation, not a complete SOFR discount curve.
If the optional SOFR source is unavailable, the snapshot records a warning and
retains the Treasury proxy. It never inserts a hardcoded rate.

## Snapshot modes

- `LIVE`: current observation; external sources may be queried.
- `ARCHIVED`: complete immutable inputs; no live retrieval is permitted.
- `MANUAL`: complete caller-supplied inputs.
- `SCENARIO`: caller-defined shocked state.

Historical `as_of` requests fail explicitly when spot, chain, rates or
dividends are missing. A historical date is not allowed to trigger a silent
current spot/rate/option-chain download.

## Discount-curve mathematics

For each maturity \(T\), a discount factor is

\[
DF(T), \qquad DF(0)=1.
\]

Manually supplied zero rates use

\[
DF(T)=e^{-z(T)T}.
\]

Treasury observations are CMT/par-yield-style quotes. For short maturities the
bootstrap uses ACT/365 simple discounting:

\[
DF(T)=\frac{1}{1+yT}.
\]

For maturities above six months, the implementation uses a semiannual coupon
convention. With coupon \(c=y/2\),

\[
1=c\sum_{t_i<T}DF(t_i)+(1+c)DF(T).
\]

Missing intermediate coupon dates are interpolated log-linearly from the
partially constructed discount curve. The final discount factor is solved so
the synthetic par instrument reprices within the documented numerical target.
The curve supports negative rates and does not force \(DF(T)\) to decrease.

Between observed bootstrap nodes:

\[
\log DF(T) = (1-w)\log DF(T_i)+w\log DF(T_{i+1}).
\]

Continuously compounded zero and simple forward rates are:

\[
z(T)=-\frac{\log DF(T)}{T},
\qquad
f(T_1,T_2)=\frac{\log(DF(T_1)/DF(T_2))}{T_2-T_1}.
\]

## Dividend mathematics

Explicit continuous yield:

\[
F_T=S_0e^{(z(T)-q)T}.
\]

Discrete dividends:

\[
PV_D(T)=\sum_{t_i\leq T}D_i\,DF(t_i),
\qquad
F_T=\frac{S_0-PV_D(T)}{DF(T)}.
\]

Only ex-dates with entitlement before the target horizon are included. A
maturity-equivalent continuous yield is:

\[
q(T)=-\frac{\log((S_0-PV_D(T))/S_0)}{T}.
\]

The equivalent yield is only an approximation for models that cannot consume
cash dividend events. It preserves the target forward but does not represent
the full path of cash dividends. American PDE pricing can consume explicit
cash events and avoids double counting by setting the continuous yield to zero
for that path.

Historical dividends are separated from announced future events and projected
events. Projections use recurring monthly/quarterly date patterns and recent
regular amounts; special-dividend treatment is heuristic. Yahoo history may be
vendor-adjusted for splits, so the projection has a documented provider-data
limitation.

## Workflow

```python
from derivpricing.marketdata.snapshot import MarketSnapshot

snapshot = MarketSnapshot("AMZN")
days = 90

rate = snapshot.get_rate(days)
discount = snapshot.get_discount_factor(days)
dividend_yield = snapshot.get_dividend_yield(days)
forward = snapshot.get_forward(days)
diagnostics = snapshot.get_market_diagnostics()
```

Explicit zero rates and discrete dividends require a supplied option-chain DataFrame named `chain`.

```python
snapshot = MarketSnapshot(
    "ABC",
    spot=100.0,
    option_chain=chain,
    rate_curve={"1M": 0.04, "1Y": 0.045},
    dividend_schedule=[
        {"ex_date": "2027-03-15", "amount": 0.60, "kind": "supplied"}
    ],
)
```

Manual `rate_curve` inputs preserve the prior public convention: they are
continuously compounded zero-rate equivalents. Live Treasury quotes are the
only path that receives the CMT par-yield bootstrap.

## Safe snapshots

New archive records use schema-tagged JSON in SQLite, with immutable
fingerprints/checksums and no automatic object execution. `restore_snapshot`
never calls a live vendor. Legacy pickle rows remain in place but are refused
by the application; a reviewed migration must explicitly convert them.

## Validation

See `tests/unit/test_market_curves.py` and the Volatility Lab archive tests.
The phase suite includes:

- zero and negative rates;
- upward and inverted curves;
- nonstandard/short maturities;
- independent par repricing;
- log-linear discount interpolation;
- forward-rate identity;
- single/multiple dividends;
- invalid prepaid forwards and schedules;
- archived restoration with network access forbidden;
- legacy pickle refusal;
- existing European/market/portfolio regressions;
- QuantLib flat continuous-curve comparison.

## Limitations and improvements

- Treasury CMT curves are a proxy, not a complete collateral/OIS curve.
- A one-point SOFR anchor is not a term OIS curve.
- Projected dividends are not corporate guidance or guaranteed payments.
- Flat maturity-equivalent yields are suitable only where the model accepts
  continuous carry; event-driven models should consume discrete cash flows.
- Historical option chains require a complete archive and are not synthesized.

Future improvements: sovereign bond cash-flow-level bootstrap, callable/Treasury
instrument calendars, explicit OIS and futures bootstrapping, corporate
dividend calendars by entitlement timestamp, split-adjusted amount lineage and
provider-independent market observation ingestion.

## References

- [U.S. Treasury Daily Treasury Rates](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve)
- [Federal Reserve Bank of New York SOFR methodology](https://www.newyorkfed.org/markets/reference-rates/sofr)
- [FRED SOFR series](https://fred.stlouisfed.org/series/SOFR)
