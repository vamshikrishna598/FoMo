# Asian Validation

Geometric prices use independently derived lognormal moments for the exact
fixing schedule, including past observations. Arithmetic MC uses an
independent fixed-step simulation and geometric control. Checks include
standard-error reduction, observation ordering, historical fixings and
deterministic payoffs. Duplicate inactive implementation blocks were removed.

See `validation/path_products.py`.
