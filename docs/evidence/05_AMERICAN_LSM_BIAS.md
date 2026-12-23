# American LSM Bias and Uncertainty

## Reproduction

Inputs are `S=100`, `r=3%`, continuous `q=1%`, `vol=25%`, 365 days,
put strikes 80/100/120, ACT/365, and matched NullCalendar dates.

| Strike | 4,000-step CRR | QuantLib CRR-4,000 | PSOR 600x400 | PSOR minus CRR |
|---:|---:|---:|---:|---:|
| 80 | 1.9419554404 | 1.9419559184 | 1.9413150504 | -0.0006403900 |
| 100 | 9.0013195512 | 9.0013208462 | 9.0006265000 | -0.0006930512 |
| 120 | 22.3384011758 | 22.3384027470 | 22.3375376075 | -0.0008635683 |

The Phase 2B 30-step production policy reproduced the three downward put
biases: `-0.0024416655`, `-0.0111608869`, and `-0.0164280362`. Calls with no
dividend and nonnegative rates remain the analytic no-exercise case.

## Production correction

LSM now uses:

- a centered/scaled quadratic design solved by reduced QR;
- separate `SeedSequence` training and valuation streams;
- 120 exercise dates by default instead of 30;
- the existing one-step discount for each backward policy regression and
  `discount**i` for each valuation exercise premium.

These are interface-preserving changes except for the corrected LSM default
schedule. Independent-stream policy fits avoid accidentally consuming the
training RNG in valuation. QR did not justify changing the quadratic policy;
degree experiments did not remove the schedule bias consistently, so no
orthogonal or higher-degree product default was introduced.

## Schedule uncertainty

20,000 training paths, 40,000 valuation paths, seed 20260215 (bias versus
4,000-step CRR):

| Strike | 15 steps | 30 steps | 60 steps | 120 steps | 120-step SE |
|---:|---:|---:|---:|---:|---:|
| 80 | -0.0055073 | -0.0026800 | -0.0015517 | -0.0011258 | 0.0004544 |
| 100 | -0.0183712 | -0.0102094 | -0.0043021 | -0.0037295 | 0.0015534 |
| 120 | -0.0378546 | -0.0186576 | -0.0116694 | -0.0046855 | 0.0030682 |

At 240 dates with the same seed the biases become `-0.0002919`,
`-0.0007322`, and `-0.0022024`. Thus the residual is predominantly
exercise-schedule/policy error, not valuation-path regression noise.

## Training and seed uncertainty

At 120 dates, increasing training from 10,000 to 40,000 paths changed the
bias by only `0.000002` (K=80), `0.000038` (K=100), and `0.000389` (K=120).
Across independent seeds 20260215-17 with 40,000 training paths, the
K=80/100/120 bias ranges were respectively `[-0.001378, -0.001072]`,
`[-0.003619, -0.002458]`, and `[-0.006820, -0.005712]`. The reported LSM
SE covers valuation paths conditional on one policy; these ranges are the
separate policy-fit uncertainty.

## Grid uncertainty

PSOR converged. Doubling the PSOR grid to 1,200 space and 800 time steps
changed its CRR error to `-0.0002315`, `+0.0000867`, and `-0.0001318`.
Independent QuantLib and CRR agree below `1.6e-6`. The PSOR grid error is
therefore distinct from, and much smaller than, the original 30-step LSM
policy bias.

**Disposition:** production remains low-biased for coarse exercise schedules
and must be converged in schedule and seed for risk-sensitive use. Scheduled
cash-dividend LSM is still unsupported; use CRR/PDE.
