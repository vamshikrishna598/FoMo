# Convertible Validation

Independent deterministic debt cash flows validate straight-bond and
call/put-adjusted bond floors. CRR limits, component sum, conversion lower
bound, delta and CS01 are checked. QuantLib CRR is an optional cross-engine
reference with disclosed convention tolerance. Additive credit spread is not
an issuer credit curve and no credit-equity dependence is assumed.

See `validation/convertible.py`.
