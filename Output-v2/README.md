# SOKA v2 experiment outputs

This folder is reserved for the v2 handout experiments; the earlier `Output/`
results are left unchanged.

The adopted configuration is **R1**: Moore-Hodgson (MH) queue repair is on,
SA keeps its 45% CPU allocation, and evaluator ILS / analytic risk / extra
scenario noise are off. `program.py` uses these same settings by default.
R1 was the only tested extension to pass the handout adoption gate.

Run the five-seed, six-instance ablation using realistic task-size-scaled FE
delay and save the records here:

```powershell
python run_all.py --seeds 1 2 3 4 5 --realistic-fe-delay --variant baseline --output-dir Output-v2
python run_all.py --seeds 1 2 3 4 5 --realistic-fe-delay --variant r1 --output-dir Output-v2
python run_all.py --seeds 1 2 3 4 5 --realistic-fe-delay --variant r2 --output-dir Output-v2
python run_all.py --seeds 1 2 3 4 5 --realistic-fe-delay --variant r4 --output-dir Output-v2
```

`r1` adds Moore-Hodgson queue repairs and selects `rho` from `{1.0, 1.15,
1.3, 1.5}` with actual FE. `r2` includes R1 and reduces SA to 12% of the
remaining CPU budget. `r4` adds evaluator-guided Metropolis/ILS. `r5` adds the
optional analytic risk objective; it was not run as a five-seed ablation
because R4 failed the handout gate.

`latency_probe.py` evaluates 256 unique P-G-N schedules at batch sizes 1, 16,
64, and 256 with a local Oracle plus an emulated 9 ms/FE delay. This measures
per-FE local cost, **not** judge IPC latency. `validate_incremental.py` checks
the new queue operator and state against the SDK surrogate. `validate_scale.py`
exercises R4 on a synthetic 1,000-task/64-VM instance with a 16 ms/FE delay.

Initial R3 probe (256 FEs per batch size): observed 15.60, 15.63, 15.56, and
15.58 ms/FE for B=1, 16, 64, and 256, respectively. Within this local test,
larger batches did not reduce per-FE cost; retain the solver's adaptive 8/16
FE batches rather than increasing batch size. Server-side protocol overhead
may behave differently and requires a Test run to measure.

## Completed five-seed results

The four full result files use the `_seeds1-2-3-4-5_delay-taskscaled` suffix.
The emulated per-FE delays are 4.5, 7.5, 9, 13, and 16 ms for 300, 500, 600,
800, and 1,000 tasks, respectively. Public instances max out at 800 tasks;
the 1,000-task test is separate and synthetic.

| Variant | Q | S | E | K | Total | Decision |
|---|---:|---:|---:|---:|---:|---|
| Baseline | 80.43 | 90.15 | 76.72 | 70.43 | 79.35 | Reference |
| R1 | 84.76 | 96.90 | 81.91 | 74.14 | 83.95 | Adopted; +4.61 total, +6.75 S |
| R2 | 85.14 | 99.58 | 82.78 | 73.11 | 84.42 | Rejected; only +0.47 vs R1 |
| R4 | 83.09 | 97.31 | 80.22 | 70.29 | 82.16 | Rejected; -1.79 vs R1 |

R5 was skipped by the protocol because R4 did not pass. Per-instance metrics,
including FE, CPU, wall time, and improvement FE counts, are in the JSON/CSV
records. The runner's FE-improvement rate counts an FE only when it sets a new
best actual fitness.

`incremental_validation.json` records 492/470/480 applied random moves on
P-G-T/P-R-T/P-S-T, with maximum incremental-versus-SDK surrogate error below
8.9e-16; all checked assignments remained RAM-eligible and sampled undo
operations restored the original state. `scale_1000x64.json` records a
feasible R4 synthetic run: 72 FE, 492 SA proposals, 2.64/3 s CPU, and
4.66/6 s wall with 16 ms emulated FE delay.

The local kit contains P-G-N, P-G-T, P-R-N, P-R-T, P-S-N, and P-S-T; it does
not include the H-G*/H-R*/H-S* graded instances shown in the handout. Local
results are therefore public-instance ablations, not a reproduction of graded
submission #163 or a guarantee on hidden data. The local runner uses the
Oracle in-process; the official judge subprocess protocol was not validated on
this Windows machine. The solver is heuristic and does not guarantee a global
optimum or a target score.
