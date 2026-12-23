# American Validation

Production methods: CRR, PSOR and LSM. Independent references use QuantLib CRR
for a matched ATM put, a corresponding European value, intrinsic exercise,
and independent finite-difference Greeks. Fast checks cover non-dividend calls,
exercise premium and multiple PSOR grids. Extended LSM basis/out-of-sample
policy validation and broad discrete-dividend schedules remain a documented
limitation.

See `validation/american_options.py`.
