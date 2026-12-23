# Variance Swap Validation

Reference checks cover log-return realized variance, annualization, settlement,
decimal/variance-point conversion, discounted notional, discrete fair variance
and independently integrated flat option strips. Finite strike coverage is
explicitly not treated as the infinite-strike identity. Central symmetric vega
is used.

See `validation/path_products.py` and `validation/greeks.py`.
