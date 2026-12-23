# CRR Convergence Policy

Original raw CRR values are unchanged:

| Steps | Error | Classification |
|---:|---:|---|
| 100 | 0.0244221555042 | REVIEW; raw fixed-step discretization |
| 1000 | 0.0024450039834 | REVIEW; raw fixed-step discretization |

Exposed diagnostic methods now report:

- raw odd/even prices and terminal steps;
- adjacent average;
- adaptive adjacent Richardson price;
- estimated leading convergence error;
- requested tolerance;
- convergence/max-step status.

At the original contract:

- Adjacent 100/101: error `0.000369294340`.
- Adjacent 1000/1001: error `0.000028955250`.
- Adaptive Richardson actual error: `0.000093683759`, with estimated error
  `0.000068902645`.

The estimated error understates actual error because leading-order
Richardson assumes asymptotic monotonic second-order convergence while raw CRR
odd/even strike alignment is oscillatory. The estimate is therefore a
convergence diagnostic, never a guaranteed error bound. BSM remains the
default European method and raw benchmark failures are not rewritten.
