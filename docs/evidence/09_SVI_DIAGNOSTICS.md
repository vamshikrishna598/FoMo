# SVI Arbitrage and Stability Diagnostics

A-015's fixed finite-grid diagnostic was extended with bounded adaptive
refinement and minimization around suspected violations. Positive variance,
admissibility, analytic first/second derivatives, wing slopes, butterfly
density and common-log-moneyness calendar increments are assessed over the
declared finite domain.

The adversarial regression detects a narrow butterfly basin with minimum
density diagnostic `-25.6541756401`; a sparse endpoint/calendar test detects a
`-0.001` total-variance increment. These rows are expected FAIL detections,
proving the diagnostic catches arbitrage rather than claiming the defective
surface is valid.

The tested domain is explicitly retained in the output. This remains a
finite-domain control, not a proof of global arbitrage freedom. Numerical
derivative checks and calibration perturbations use the actual SVI
parameterization; the production calibration methodology is unchanged.
