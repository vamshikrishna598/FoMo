# Barrier Validation

All up/down, in/out, call/put combinations are checked through in+out equals
vanilla parity. Analytic, bridge MC and PDE methods remain distinct; discrete
monitoring is not substituted for continuous monitoring. Historical barrier
state is external evidence, never inferred from current spot.

See `validation/path_products.py`.
