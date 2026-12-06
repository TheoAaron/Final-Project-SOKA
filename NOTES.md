# SOKA experiment notes

## Fase 0 - pemahaman kit

### API dan model
- `soka_sdk.run(solve)` reads the judge's JSON init message, creates `Problem`,
  `_Evaluator`, and a seed-specific `random.Random`, then calls
  `solve(problem, evaluate, rng)`.
- `Problem.n` and `Problem.m` are task/VM counts. Task data is available as
  `est_length`, `deadline`, and `ram_req`; VM data is available as `mips`,
  `pes`, `rate`, and `ram`.
- `problem.eligible_vms(i)` returns the only valid destinations for task `i`;
  check this for every assignment change to preserve the RAM constraint.
- `problem.surrogate(assign, prio)` computes the estimated fitness without
  consuming FE. It validates RAM feasibility and follows per-VM priority order.
- `evaluate([(assign, prio), ...])` returns `Result(fitness, feasible, reason)`
  objects and consumes one FE per solution, including duplicate schedules.
  `evaluate.used` and `evaluate.remaining` expose FE usage. Do not send duplicate
  schedules; `BudgetExhausted` signals that no more FE are available.
- `problem.cpu_limit_s` is the CPU limit in seconds. Use
  `time.process_time()` and leave a safety margin before returning.
- `assign[i]` is a VM index. Lower `prio[i]` runs first on its assigned VM;
  passing `None` uses task ID as the tie-break/default order.
- The SDK's `run` sends the best feasible evaluated schedule if `solve` returns
  nothing or raises, so evaluating a good initial schedule early is important.
- Actual evaluation uses hidden task lengths; surrogate uses estimates. Oracle
  fitness is rounded to four significant digits at the SDK boundary.

### Instance format
Public JSON stores VM descriptors (`pes`, `mips`, `ram_mb`, `rate_per_s`), task
estimates/deadlines/RAM requirements, weights, constraints, normalization
bounds, limits, and public anchors. The adjacent `.oracle.json` stores actual
lengths for the local judge only. The solver must not read oracle files.

### Baseline experiment
- Command requested by the kit: `python judge.py run examples/local_search.py
  --instance instances/P-G-T.json --seed 1`.
- Environment issue: the local judge's `preexec_fn` is unsupported on Windows.
  The command stopped before launching the solver. To still measure the example,
  I invoked its `solve` function with the SDK `Problem` and the kit's `Oracle`
  in-process, preserving FE accounting and actual/estimated fitness behavior.
- `examples/local_search.py`, P-G-T, seed 1: actual fitness **1.18956983**,
  **1,500/1,500 FE**, feasible; makespan 1856.5 s, cost 3922.325, DI 0.4090,
  SLA 0.06266, penalty 0, Quality **70.8**. Its GA anchor is 1.15936 and
  best-heuristic anchor is 1.25787, so the example improves on the heuristic
  but misses GA.
- All six public anchors, budgets, and CPU limits are loaded by `run_all.py`;
  comparative multi-seed results will be added after the hybrid solver exists.
- `calibration.json` describes source-level length distributions and a
  tempered estimate-error distribution/conditional quantiles. It does not expose
  each task's actual length or a directly observable task-to-actual correction,
  so the solver does not treat its aggregate quantiles as known task durations.
  Its tempered error multiplier has median 1.0 and broad tails (5th percentile
  about 0.646, 95th about 2.441), which supports treating estimates as noisy
  signals rather than applying one deterministic factor to every task.

### Key design implication
The official surrogate evaluates estimated, not actual, durations, while FE
returns only actual fitness. Candidate search therefore needs the required
simulated-annealing + 2-opt steps to use surrogate scoring, with FE reserved
for early incumbents and diverse high-ranked candidates. Never describe a
surrogate minimum as an actual optimum; the hidden actual lengths prevent that
claim.

## Fase 1 - fondasi heuristik dan kepatuhan
- Added `program.py`. EDD-MCT is FE #1; Min-Min, long-job, deadline-slack, and
  cost-aware alternatives are compared by the surrogate before FE selection.
- Every initial placement uses `eligible_vms(i)`. A relocation only selects an
  eligible destination; assignment swaps require both directions to be
  eligible. Public P-R-N has the tightest RAM eligibility (15 eligible VMs for
  at least one task; mean 44.1/52), so this is not just a theoretical guard.
- Public instances currently have no cost cap. Cost and configured caps are
  included through the instance fitness/surrogate; a cap is a soft penalty,
  not a hard-feasibility requirement.
- P-G-T seed 1 seed variants (actual oracle fitness; surrogate in parentheses):
  EDD-MCT 1.316899 (1.147631), long-job 1.257871 (1.059584), slack 1.306963
  (1.138042), cost 1.341746 (1.150268). This clearly shows why the smallest
  surrogate alone must not be reported as actual quality.
- The long-job seed exactly matches P-G-T's best-heuristic anchor 1.257871.
  The EDD seed was evaluated first even though its actual score is worse.

## Fase 2 - simulated annealing and 2-opt
- Added simulated annealing over eligible-VM relocation, RAM-safe cross-VM
  swaps, and queue-order 2-opt segment reversals.
- Added `DeltaSurrogate`, which caches per-VM makespan/load/cost/response/SLA
  components and recombines global components after recomputing affected VM
  queues. Compared with `problem.surrogate` on 100 successive random schedule
  changes each for P-G-T, P-R-T, and P-S-T: all 300 incremental scores matched
  within 1e-10.
- Exact schedule-key and feature caches avoid repeated surrogate work; CPU
  guard stops search at 86% of `cpu_limit_s`.

## Fase 3 - evaluator budget and online calibration
- `submit()` is the only explicit FE call site. It filters duplicates using a
  canonical, compact schedule key and sends small top-ranked batches. Tight
  instances use batch size 4, normal instances 8, and up to two additional
  neighbors of the best actual schedule when budget remains.
- Each FE adds the surrogate/actual pair to a regularized residual model.
  Candidate descriptors encode estimated workload placement by VM tier and
  placement of the longest jobs. Learned corrections are clipped at ±25%.
- First delta-based P-G-T seed 1 run: fitness 1.176695, 1,457 FE; this improves
  on the local-search example baseline (1.189570) but remains above GA anchor
  1.159359. This result is an observed heuristic outcome, not a proof of
  optimality.
- Windows compatibility note: public-instance experiments use `run_all.py`,
  which calls the same `solve`, `Problem`, and kit `Oracle` in-process. The kit
  CLI cannot run its subprocess here because `preexec_fn` is Unix-only. This
  runner still measures actual fitness and FE usage but not the judge's process
  protocol/sandbox.

## Fase 4 - feasibility, scale, and robustness
- Incremental fitness equivalence was checked across three dataset families;
  randomized move checks preserve valid VM assignments on those public inputs.
- Full public six-instance, three-seed results and consistency are recorded
  below. The final-component diagnostics for P-G-N, P-R-N, and P-S-N are
  included in the Fase 5 analysis.
- Synthetic scale smoke test: 1,000 tasks / 64 VMs, 3.0 s CPU budget; returned a
  feasible schedule in 2.59 s, using 44 FE. This exercises the target size but
  does not certify performance on unavailable hidden data. Public max is 800
  tasks / 52 VMs. The local judge's process timeout is unavailable on Windows.

## Fase 5 - iterative evidence

### Preliminary one-seed sweep (before incremental scorer optimization)
| Instance | Fitness | Random | Heuristic | GA | BKS | Q | S | E | K | Total |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P-G-N | 1.244395 | 2.917 | 1.299 | 1.168 | 1.095 | 62.6 | 100 | 62.0 | 59.6 | 65.8 |
| P-G-T | 1.190383 | 2.704 | 1.258 | 1.159 | 1.069 | 70.6 | 100 | 63.9 | 73.2 | 72.9 |
| P-R-N | 1.056998 | 1.741 | 1.087 | 0.962 | 0.881 | 57.2 | 100 | 57.2 | 63.2 | 62.4 |
| P-R-T | 1.454373 | 4.212 | 1.471 | 1.443 | 1.403 | 67.5 | 100 | 62.0 | 62.6 | 69.2 |
| P-S-N | 1.602062 | 4.306 | 1.625 | 1.520 | 1.431 | 56.6 | 100 | 56.4 | 68.6 | 62.7 |
| P-S-T | 1.483721 | 3.649 | 1.549 | 1.523 | 1.429 | 88.4 | 100 | 77.0 | 75.8 | 86.0 |

This table is preliminary and intentionally retained as historical evidence;
it predates `DeltaSurrogate` and is not the final multi-seed score table.
P-S-T is the only preliminary case better than the GA anchor. GoCJ and
Synthetic have a particularly visible surrogate/actual ranking problem; SDSC
tight behaves better for this seed. The current model cannot infer task-level
actual durations from a scalar fitness, so residual calibration is only a
partial remedy.

### Final delta-based hybrid sweep (3 seeds: 1, 2, 3)
Values below are the final current solver's median fitness and the official
anchor order (random / heuristic / GA / BKS). `S`, `E`, `K`, and total use the
kit's scoring functions; FE is average used across the three seeds.

| Instance | Median fitness | Random | Heuristic | GA | BKS | Q | S | E | K | Total | Mean FE |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P-G-N | 1.235372 | 2.917 | 1.299 | 1.168 | 1.095 | 64.6 | 100.0 | 64.0 | 63.5 | 67.9 | 1,761 |
| P-G-T | 1.173417 | 2.704 | 1.258 | 1.159 | 1.069 | 75.7 | 92.5 | 65.4 | 72.8 | 75.4 | 1,466 |
| P-R-N | 1.062290 | 1.741 | 1.087 | 0.962 | 0.881 | 56.0 | 100.0 | 56.1 | 63.3 | 61.5 | 1,853 |
| P-R-T | 1.452450 | 4.212 | 1.471 | 1.443 | 1.403 | 69.6 | 100.0 | 62.8 | 62.4 | 70.5 | 1,585 |
| P-S-N | 1.578159 | 4.306 | 1.625 | 1.520 | 1.431 | 63.4 | 81.8 | 61.2 | 66.6 | 65.4 | 1,778 |
| P-S-T | 1.500576 | 3.649 | 1.549 | 1.523 | 1.429 | 84.8 | 97.8 | 78.3 | 74.4 | 83.6 | 1,424 |

Interpretation: P-S-T is the only instance whose median beats the GA anchor.
P-R-N is weakest on Q (56.0): the schedule is only modestly better than its
heuristic anchor and remains 0.1005 fitness above GA. P-S-N has the weakest
stability (S=81.8; CV=1.32%). P-G-N and P-R-N also have low E (64.0 and 56.1),
and none of the normal-tier runs used more than about 2,300 of 12,000/16,000 FE
before the CPU guard; the limiting resource was search CPU, not the FE budget.
The P-G-T EDD check also showed a large ranking error (surrogate 1.147631 vs
actual 1.316899); its Min-Min seed had 1.215708 surrogate vs 1.415551 actual.
This supports estimate/actual mismatch as one cause, but does not prove it is
the only cause on other families.

### Weighted-component diagnosis (one seed; diagnostic, not final score table)
| Instance | Makespan term | Cost term | Imbalance term | SLA term | Penalty |
|---|---:|---:|---:|---:|---:|
| P-G-N | 0.45590 | 0.69277 | 0.05425 | 0.03246 | 0 |
| P-R-N | 0.47268 | 0.47394 | 0.06683 | 0.04782 | 0 |
| P-S-N | 0.65038 | 0.90959 | 0.01746 | 0.02390 | 0 |

P-R-N's weakness is mostly its makespan and cost contributions, not penalty or
imbalance; its one-seed SLA contribution is smaller (0.04782). P-G-N and
P-S-N are also cost-dominated. All public instances have no cost cap, so the
penalty term was zero. In P-S-N, SLA/late counts vary more across seeds and the
SDSC lengths have a heavy-tailed distribution; that is consistent with, but does
not prove, the observed 1.32% CV.

### Ablation (P-G-T, seed 1)
| Variant | Actual fitness | FE | Notes |
|---|---:|---:|---|
| EDD-MCT only | 1.316899 | 1 | weak actual result despite 1.147631 surrogate |
| Kit `local_search.py` | 1.189570 | 1,500 | baseline |
| Hybrid, no residual calibration | 1.180415 | 1,471 | same solver, residual correction disabled |
| Hybrid, no 2-opt | 1.179211 | 1,235 | same solver, queue reversals replaced with assignment moves |
| Full hybrid SA + 2-opt + calibration | 1.164447 | 1,482 | best of these tested variants |

This is a directional ablation, not a fixed-FE controlled study: each variant
has different CPU cost and consequently reaches a different FE count. On this
seed, the complete method improves on both removed-component variants, but the
margin should not be generalized without more ablations/seeds.

### Handout repair smoke tests (2026-12-05; preliminary, one seed each)
The handout's P1-P8 changes were applied while keeping the required hybrid
SA + 2-opt method. The former solver's median 3-seed baseline is retained above;
these smoke tests only check the new implementation before the full five-seed
sweep completes.

| Instance | Fitness | Q | Total | FE | CPU / limit | Wall / limit | SA proposals/s |
|---|---:|---:|---:|---:|---:|---:|---:|
| P-G-T | 1.138371 | 84.7 | 83.4 | 1,146 | 8.03 / 15 s | 24.66 / 30 s | 17,944.8 |
| P-G-N | 1.204765 | 71.6 | 73.4 | 1,793 | 14.34 / 25 s | 41.01 / 50 s | 15,202.9 |

Both use seed 1 and emulate 5 ms per FE. CPU stayed below 90% of the limit and
wall time below 85%; P-G-T used less than its full FE budget because the
wall-clock guard stopped search first. Against the handout's profiled baseline
of about 600 iterations/s, these measured SA proposal rates exceed the 5x
throughput target by more than 25x on these two cases. These are not multi-seed
score claims.

The five-feature residual regression was removed: it was recalibrated during
the SA phase, which made acceptance compare changing ranks, and its prior
ablation was uncontrolled. The SDK's `Problem.raw` is built from
`Instance.public_dict()`, which omits anchors and compliance references, so the
P6 experiment uses the handout's fallback constant 0.3; it is not enabled in
the core production options without five-seed evidence.

The first full five-seed sweep exposed that K was allocated backwards for P4
(120 samples tight, 200 normal). It is preserved in
`Output/pre_k_adjust_core_seeds1-2-3-4-5_delay5ms.json`; it averaged 79.6
total points and is historical only. After correcting K to 200 tight / 120
normal, a scale test showed that setup could consume the nominal SA window.
The solver now allocates 45% of CPU time remaining at SA entry, so setup cannot
use up the entire annealing phase; the rest is available for evaluator-guided
local search. Intermediate corrected-K results with the earlier static
deadline, the adaptive deadline, and a later nominal-floor experiment are
preserved as `Output/pre_dynamic_sa_core_seeds1-2-3-4-5_delay5ms.json`,
`Output/pre_sa_budget_floor_core_seeds1-2-3-4-5_delay5ms.json`, and
`Output/pre_nominal_sa_floor_core_seeds1-2-3-4-5_delay5ms.json`.

### Final five-seed hybrid results
Core variant, seeds 1-5, 5 ms emulated evaluator delay per FE, K=200 tight /
120 normal. Scores and runtime summaries are generated from the per-seed
records in `Output/core_seeds1-2-3-4-5_delay5ms.json` and
`Output/core_seeds1-2-3-4-5_delay5ms.csv`.

| Instance | Median fitness | Q | S | E | K | Total | Mean FE | Mean CPU s | Max wall s | SA proposals/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P-G-N | 1.191181 | 74.7 | 91.1 | 74.5 | 63.8 | 74.7 | 1,929 | 13.27 | 41.20 | 15,167 |
| P-G-T | 1.150240 | 82.0 | 96.8 | 70.7 | 67.4 | 79.6 | 1,077 | 8.36 | 24.69 | 18,428 |
| P-R-N | 0.993585 | 72.4 | 97.4 | 70.3 | 75.4 | 75.0 | 2,983 | 21.14 | 65.80 | 14,048 |
| P-R-T | 1.432434 | 85.2 | 100.0 | 76.7 | 68.2 | 82.9 | 1,768 | 14.15 | 41.10 | 17,344 |
| P-S-N | 1.505747 | 83.2 | 92.0 | 82.9 | 66.0 | 81.4 | 1,972 | 12.62 | 41.22 | 16,384 |
| P-S-T | 1.496481 | 85.7 | 88.0 | 83.0 | 70.1 | 83.2 | 1,092 | 8.46 | 24.67 | 20,623 |

Across all six instances the average component/total scores are Q=80.53,
S=94.23, E=76.35, K=68.50, and total=79.47. Four of six instances reach Q≥80.
All runs remained within the solver's CPU and wall-clock guards. The weakest
total is P-G-N (74.7); P-R-N also has relatively low Q (72.4). The result is a
strong heuristic outcome, not a proof of global optimality: hidden actual task
lengths differ from surrogate estimates, and the finite SA/2-opt search can
miss better schedules. The target Q threshold is met on four instances, but
P-S-T stability is 88.0, below the per-instance 90-point target; the overall
mean S is 94.23. P5/P6 optional variants remain disabled because no five-seed
comparison supports adopting their extra noise scenarios or SLA weight.

Validation:
- Incremental state: 500 moves each on P-G-T, P-R-T, and P-S-T; all checked
  moves were RAM-feasible, undo restored the original state, and maximum
  absolute score error versus `Problem.surrogate` was below 1.4e-15.
- Scale smoke test: synthetic 1,000-task / 64-VM instance, feasible within the
  3 s CPU / 6 s wall limits, with SA enabled after the deadline correction.
  This is a scale smoke test, not a quality guarantee on hidden instances.
- The runner uses local Oracle actuals and emulates 5 ms per FE; this is not the
  official judge subprocess protocol. The provided CLI remains unverified on
  Windows because its `preexec_fn` is Unix-only.

## Fase 6 - documentation
`STRATEGY_CARD.md` explains the algorithm and AI-use declaration.
`EXPLAIN.md` contains a code map and 16 oral-exam questions/answers.

## Fase 7 - handout v2 adoption and final validation

The preceding phases record the earlier core solver and remain historical.
For handout v2, the five-seed sweep on the six available public instances was
rerun using task-scaled FE delay (4.5 ms at 300 tasks, 7.5 ms at 500, 9 ms at
600, and 13 ms at 800). The accepted production configuration is R1:
Moore-Hodgson (MH) queue repairs, a 45% nominal SA allocation, no ILS, no
analytic-risk objective, and no scenario noise. The guard remains 88% CPU and
82% wall time.

| Variant | Q | S | E | K | Total | Relative to prior stage | Gate |
|---|---:|---:|---:|---:|---:|---|---|
| Baseline | 80.43 | 90.15 | 76.72 | 70.43 | 79.35 | Reference | — |
| R1 | 84.76 | 96.90 | 81.91 | 74.14 | 83.95 | +4.61 total, +6.75 S vs baseline | Adopt |
| R2 | 85.14 | 99.58 | 82.78 | 73.11 | 84.42 | +0.47 total vs R1 | Reject: below +1.0 |
| R4 | 83.09 | 97.31 | 80.22 | 70.29 | 82.16 | -1.79 total vs R1 | Reject |

R5 was skipped because R4 did not pass. The per-instance R1 results and its
resource/improvement telemetry are:

| Instance | Q | S | E | K | Total | Mean FE | Mean CPU s | Max wall s | Mean SA iterations | Improving FE mean (%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| P-G-N | 79.17 | 100.00 | 78.37 | 69.41 | 79.67 | 1,849 | 13.44 | 41.23 | 127,572 | 55.8 (3.02%) |
| P-G-T | 82.33 | 100.00 | 76.62 | 71.36 | 81.59 | 1,037 | 8.98 | 24.71 | 93,954 | 49.6 (4.79%) |
| P-R-N | 80.89 | 89.94 | 78.66 | 78.53 | 81.11 | 2,929 | 22.07 | 65.85 | 191,678 | 138.8 (4.74%) |
| P-R-T | 86.67 | 100.00 | 83.29 | 71.50 | 85.22 | 1,725 | 15.42 | 41.10 | 146,757 | 23.6 (1.37%) |
| P-S-N | 85.92 | 100.00 | 85.86 | 72.66 | 85.33 | 1,857 | 13.33 | 41.25 | 135,585 | 25.0 (1.34%) |
| P-S-T | 93.60 | 91.47 | 88.65 | 81.37 | 90.81 | 1,032 | 9.01 | 24.73 | 103,201 | 29.6 (2.85%) |

An improving FE means the evaluator produced a new global best actual fitness.
All result files are in `Output-v2/`; filenames use `delay-taskscaled` to
identify the per-instance delay model. The runner now reports evaluator wall
time, CPU outside evaluation, FE improvement count/rate, and correct delay
labels. It calls the public Oracle in-process, not the official judge
subprocess.

The R3 local probe measured 15.60, 15.63, 15.56, and 15.58 ms/FE for batches
1/16/64/256, respectively. Since batching did not reduce local per-FE latency,
the existing adaptive 8/16 batch sizes were retained; judge IPC behavior still
requires an official Test run.

Final validation:
- `validate_incremental.py`: 492, 470, and 480 valid moves were applied on
  P-G-T, P-R-T, and P-S-T. Maximum incremental-score disagreement with the SDK
  surrogate was below 8.9e-16; checked moves maintained RAM eligibility and
  sampled undo operations restored their original state.
- `validate_scale.py`: synthetic 1,000-task / 64-VM R4 run was feasible,
  performed 492 SA proposals and 72 FE, and used 2.64/3 s CPU and 4.66/6 s
  wall with 16 ms emulated FE delay.
- `py_compile` passed for the solver, runner, and three `Output-v2` scripts;
  Pylance reported no syntax errors in `program.py` or `run_all.py`.
- A default-options P-G-T smoke test returned a RAM-feasible schedule, used
  1,500 FE, and reached actual fitness 1.13451934 (seed 7).

These are heuristic results, not proofs of optimality. The kit lacks the
handout's H-* graded instances, and the official submission protocol was not
validated locally. No 90-point target or hidden-instance performance is
promised.
