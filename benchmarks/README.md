[FoMo](../README.md) / Performance

# What did batching save?

[Recorded measurements](performance_comparison.csv) compare identical workloads on the original development machine. Times are milliseconds. The IV benchmark isolates inversion from data retrieval and surface fitting.

![Original and batched IV solver times](../docs/images/plots/timing.png)

At 1,000 quotes the recorded numerical difference was below 3 × 10⁻¹³. The performance ratio applies to that machine and workload.

| Workload | Reference | Revised | Ratio |
|---|---:|---:|---:|
| 500 quotes | 31.715 | 0.785 | 40.41× |
| 1,000 quotes | 58.037 | 1.180 | 49.18× |
| Group 500 repeated positions | 1.522 | 1.179 | 1.29× |
| 500 trades, four-factor scenario | 12.831 | 5.485 | 2.34× |

The batch solver updates only unconverged rows and sends difficult inputs through a scalar fallback. Maximum reported IV differences were below 3 × 10⁻¹³. The 1,000-quote run used 335,658 traced peak bytes versus 200,616. Check [the equivalence tests](../tests/unit/test_phase5_performance_cache.py) before interpreting speed.

For the autocall test, filtering active paths took 31.79 ms versus 30.11 ms for the original implementation. The [recorded trial](phase5_remaining.json) retained the original method. A larger path count alone does not establish that filtering pays off.

## Rerun from the project root

```bash
python benchmarks/profile_phase5_remaining.py --repetitions 10
python benchmarks/build_performance_comparison.py
```

The first script writes local_remaining JSON and CSV. The second writes local_comparison.csv using that scenario result and fresh IV and grouping trials. Preserve the checked-in measurement files when committing. Report environment, numerical budget and memory alongside latency. Benchmark a diverse portfolio before extrapolating repeated-position timings.
