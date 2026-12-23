# Volatility Model Validation

Independent references cover BSM Brent IV and price residual, linear total
variance, raw-SVI derivatives and adaptive butterfly/calendar searches, flat
Dupire identity with effective tolerance, Heston Feller/QuantLib/MC and
calibration holdouts. Adaptive checks describe their finite requested domains;
they are not global arbitrage proofs. Heston Feller is diagnosed but remains
an opt-in production calibration policy.

See `validation/volatility/`.
