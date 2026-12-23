# Digital Validation

Independent cash/asset call/put formulas and vanilla replication validate all
four payout combinations. Spread-width replication and exact terminal payoff
identities are checked. QuantLib digital engine checks are unavailable in the
installed build and are labeled `UNAVAILABLE`. Constant-volatility digitals
are not treated as smile-consistent strike derivatives.

See `validation/digital_options.py`.
