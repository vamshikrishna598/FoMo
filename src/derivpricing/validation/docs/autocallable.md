# Autocallable Validation

An independent scalar cash-flow engine processes deterministic performance
paths, coupon/memory conditions, autocall, knock-in and terminal redemption.
Price, coupon PV, principal PV, call/maturity/loss probabilities, expected life
and fair coupon are reconciled. Production vectorized MC is compared only on
common deterministic paths.

See `validation/autocallable.py`.
