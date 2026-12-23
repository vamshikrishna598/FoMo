# European Validation

Production models: BSM, CRR, CN PDE, regular/antithetic/control MC, local-vol
and Heston MC/Fourier. Independent references: separate BSM formula, QuantLib
analytic, Brent IV and BSM/IV round trip. Coverage includes parity, bounds,
zero vol, signed carry, Greek bumps, CRR 25–4,000 steps, PDE grids and
fixed-seed MC. Default fast reference is analytic BSM. Raw CRR errors remain
visible; 4,000-step tail policy is not a monotonic-convergence guarantee.

See `validation/european_options.py`.
