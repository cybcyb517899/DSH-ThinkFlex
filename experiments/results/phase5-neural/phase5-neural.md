# Phase 5 — LIF / Adaptive Threshold / Inhibition Experiment

- Generated: `2026-12-20T09:17:01.861891+00:00`
- Events per run: `120`
- Seeds per cell: `5`
- Workers: `4`, capacity per tick: `2.0`, horizon: `1500`
- Workloads: `random-120`, `burst-120`
- Admission-cost regimes: `0.0` (no overhead), `1.0` (overhead)

## Model

Each worker is a LIF neuron.  When it spikes it admits one pending task.
Active tasks share `capacity_per_tick`; each admission can also consume
`admission_cost` capacity in that tick.  The baseline is work-conserving
round-robin and does not use neurons.  The neural modes isolate:

- `lif_fixed`: fixed threshold, no adaptive threshold, no inhibition;
- `lif_adaptive`: threshold rises after a spike and decays back;
- `lif_inhibitory`: adaptive threshold plus a global inhibition signal
  proportional to the previous tick's spike count.

The input floor prevents low-priority tasks from starving forever.

## Aggregate results

### no admission overhead

| Workload | Mode | Completion | On-time | Mean flow | Mean wait | Mean tardiness | Spikes | Wasted |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| random-120 | baseline | 1.000 | 0.308 | 47.818 | 42.857 | 38.700 | 0.00 | 0.00 |
| random-120 | lif_fixed | 1.000 | 0.268 | 65.038 | 61.243 | 55.765 | 120.20 | 0.20 |
| random-120 | lif_adaptive | 1.000 | 0.265 | 69.418 | 65.872 | 60.115 | 120.60 | 0.60 |
| random-120 | lif_inhibitory | 1.000 | 0.262 | 73.528 | 70.288 | 64.280 | 120.60 | 0.60 |
| burst-120 | baseline | 1.000 | 0.832 | 6.243 | 1.688 | 0.500 | 0.00 | 0.00 |
| burst-120 | lif_fixed | 1.000 | 0.650 | 12.040 | 8.372 | 5.047 | 120.80 | 0.80 |
| burst-120 | lif_adaptive | 1.000 | 0.642 | 18.995 | 15.485 | 11.912 | 120.40 | 0.40 |
| burst-120 | lif_inhibitory | 1.000 | 0.597 | 23.955 | 20.635 | 16.762 | 120.40 | 0.40 |

### admission cost 1

| Workload | Mode | Completion | On-time | Mean flow | Mean wait | Mean tardiness | Spikes | Wasted |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| random-120 | baseline | 1.000 | 0.167 | 79.602 | 72.602 | 69.480 | 0.00 | 0.00 |
| random-120 | lif_fixed | 1.000 | 0.160 | 91.088 | 85.668 | 81.038 | 120.80 | 0.80 |
| random-120 | lif_adaptive | 1.000 | 0.157 | 96.967 | 91.727 | 86.870 | 120.40 | 0.40 |
| random-120 | lif_inhibitory | 1.000 | 0.173 | 97.410 | 92.745 | 87.443 | 120.80 | 0.80 |
| burst-120 | baseline | 1.000 | 0.415 | 24.537 | 17.547 | 15.483 | 0.00 | 0.00 |
| burst-120 | lif_fixed | 1.000 | 0.408 | 36.793 | 31.425 | 28.040 | 120.20 | 0.20 |
| burst-120 | lif_adaptive | 1.000 | 0.408 | 41.553 | 36.400 | 32.785 | 120.00 | 0.00 |
| burst-120 | lif_inhibitory | 1.000 | 0.418 | 44.435 | 39.812 | 35.847 | 120.20 | 0.20 |

## Findings

- All four modes completed every event in both workloads and both
  admission-cost regimes within the 1500-tick horizon.
- The neural modes consistently increased mean flow time relative to
  the work-conserving baseline.  Gating is a rate limiter here, not a
  throughput improvement.
- On-time rate differences are small and depend on the workload and
  seed; no consistent improvement over baseline was observed.
- Total spike counts are roughly one per event in every neural mode
  (mean 120.0–120.8).  Adaptive threshold and inhibition therefore do
  not reduce the number of admissions in this backlogged model; their
  effect appears as additional ticks and higher flow time instead.
- Wasted spikes are near zero because the input floor keeps pending
  work available until the queue drains.

## Interpretation

Under this synthetic model, LIF gating, adaptive thresholds and
inhibition do not clearly improve resource scheduling.  They are useful
as tunable admission-rate controls, but a real decision requires
measurements with actual model/tool costs.  The module is therefore
kept opt-in and is not wired into the default Governor path.

Raw per-seed results are in `phase5_results.json`.
