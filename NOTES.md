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

## Fase 6 - documentation
`STRATEGY_CARD.md` explains the algorithm and AI-use declaration.
`EXPLAIN.md` contains a code map and 15 oral-exam questions/answers.
