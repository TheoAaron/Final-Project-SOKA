# Code map and oral-exam preparation

## Code map

`program.py` is the one-file solver submitted to the judge.

1. **`_queues`, `_normalize`** are used when constructing initial schedules.
   The iterative SA path keeps already ordered queues and does not normalize or
   sort all tasks on every proposal.
2. **`ScheduleState`** stores `assign`, per-VM ordered queues, and per-VM
   fitness components. `recompute(vms)` recalculates only changed queues; the
   global objective then combines makespan, cost, imbalance, response/SLA, and
   configured cap penalties.
3. **`_edd_mct`, `_min_min`, `_greedy_variant`** build EDD-MCT, Min-Min, and
   long-job, slack, and cost-aware seeds. Initial placements use eligible VMs.
4. **`_moore_hodgson_order`** orders one VM queue by EDD and defers the longest
   estimated job whenever a due date is missed. `rho` scales estimated
   durations to account for their observed optimism; the solver tests
   `{1.0, 1.15, 1.3, 1.5}` with actual FE and keeps the best. This classical
   single-machine heuristic is only an approximation for a multi-core VM.
5. **`_random_move`, `_apply_move`, `_undo_move`** implement relocation, a
   RAM-safe cross-VM swap, short 2-opt reversal, adjacent swap, small Or-opt,
   and MH repair on a single VM. Only affected queue copies and component
   values are kept in the undo record.
6. **`_urgent_tasks`** precomputes the urgent task subset once. `_scenario_lengths`
   creates optional fixed duration scenarios for the P5 experiment; production
   defaults to the original estimate only.
7. **`solve` initial phase** evaluates EDD first, screens a small EDD
   neighborhood, evaluates up to three alternative heuristic seeds, and
   evaluates the MH rho candidates. R1 defaults to MH enabled.
   It starts SA from the best seed under the selected surrogate objective.
8. **SA calibration and loop** sample 300 moves for uphill deltas, set
   `T0=median/1.2`, and cool geometrically to `0.02*T0` according to elapsed
   CPU time. SA acceptance compares the same raw surrogate objective on both
   sides. MH repair is one of its possible queue moves; SA does not call the
   evaluator on every proposal.
9. **Evaluator call site:** `submit()` invokes `evaluate(schedules)`. Each
   schedule costs one FE, regardless of batch size. `evaluated` stores
   per-VM queue-order keys so the same schedule is not resubmitted.
10. **Evaluator-guided local search** uses remaining time to sample 200
   candidates for tight budgets or 120 for normal budgets around the best
   actual schedule. It evaluates up to 8 or 16 candidates: the best surrogate
   candidates plus random exploration.
11. **Runtime guards and return:** search stops at 88% CPU or 82% wall time.
    The returned schedule is the best feasible schedule observed through
    evaluator results (or the SDK's best schedule if a budget exception occurs).
12. **Optional v3 calibrated length heuristic:** `_batch_model` predicts probe
    fitness and its Jacobian in batches; `_fit_task_errors` fits per-task
    duration corrections with Levenberg-Marquardt. Probe FE are capped, a
    held-out validation gate can reject/shrink the fit, and only experimentally
    validated instance families are eligible. `clh-online` optionally refits
    from later FE in 500-FE intervals, subject to the same CPU and validation
    guards.

## Parameter choices
- The 300 uphill samples calibrate temperature to each instance's move scale;
  median uphill acceptance at T0 is approximately `exp(-1.2) = 0.30`.
- Time-based cooling still reaches its target even when iteration throughput
  varies with task count or CPU speed.
- SA has a nominal 45% CPU allocation. If initialization overruns that window,
  the deadline shifts later, still bounded by the overall 88% CPU guard. The
  remaining time supports actual evaluator-guided neighborhood search,
  especially important when surrogate ranking is noisy.
- Short queue reversals (2–8 tasks), late-task queue preference, adjacent
  swaps, and Or-opt are intended to make 2-opt changes locally meaningful.
- R1 is the adopted default. R2's 12% SA allocation did not improve total by
  the required 1.0 point over R1; R4's ILS/Metropolis decreased total by 1.79
  points. R5's analytic-risk variant was not run after R4 failed gating.
- P5's fixed lognormal scenarios and P6's extra SLA weight remain disabled.
- Five-feature residual regression was removed: it had weak, uncontrolled
  ablation evidence and added ranking instability. CLH is separate and
  experimental: CLH-only gained 0.69 total points but failed the +1.0 and
  Synthetic fallback gates. CLH-online gained 0.85, passed the fallback gate,
  but still missed +1.0. Neither replaces R1 as the default.
- `run_all.py` can use task-scaled emulated evaluator delay. This is not a
  measurement or guarantee of server-side latency.

## CLH model and safeguards

For each task, CLH models the hidden duration as
`L_i = est_i * (1 + e_i)`. Given probe schedules and their actual evaluator
fitness, it minimizes

`sum_k ((F_actual[k] - F_model[k]) / sigma_n)^2 + sum_i (e_i / 0.35)^2`,

with `sigma_n = 1e-3`. The Gaussian prior regularizes task effects that the
scalar fitness observations cannot uniquely identify. Levenberg-Marquardt
damping accepts or rejects each nonlinear update; a 15% held-out set selects
the shrink factor and rejects the fit unless holdout RMSE is below 70% of the
unmodified baseline. Unsupported or under-budget families fall back to the
original estimates.

The vectorized model simulates fixed-priority queues by VM; a multi-core VM
assigns each task to its earliest-free core. For task `i`, the Jacobian uses
`dF/de_i = est_i * dF/dL_i`. The smooth components are

```
dF/dL_i = w_cost*r/(mips*cost_norm)
        + w_makespan*[critical core]/(mips*makespan_norm)
        + w_sla*(late suffix count)/(mips*n*makespan_norm)
        + w_imbalance*dDI/dL_i
```

where `dDI/dL_i` is computed from the effect on the selected VM's busy load,
the maximum/minimum normalized VM loads, and their mean. The discrete late-task
count has no derivative and is omitted from the Jacobian; the actual nonlinear
fitness remains in the objective and validation. Finite-difference checks
validate the smooth SLA gradient.

For the imbalance term, with `B_v = busy_v / pes_v` and
`mean_B = mean(B_v)`, the derivative is

```
dDI/dL_i = ([v is max-load VM] - [v is min-load VM])/(mips*pes*mean_B)
           - DI/(mean_B*number_of_VMs*mips*pes)
```

Mass reassignment probes are informative because they vary task-to-VM load
across many schedules, avoiding the nearly collinear observations produced by
only one-move neighbors. To protect E, the solver evaluates its seed/EDD
neighborhood/MH candidates first, then spends at most 10% of the probe FE on
surrogate-ranked one-move neighbors of the current actual incumbent. The
remaining mass-reassignment probes are surrogate-ranked before batch
evaluation; their total, including the neighbors, stays within the 30% FE cap.
After a fit is accepted, calibrated states are rebuilt, SA retains at least
35% of the CPU budget, and a small set of post-SA candidates is evaluated.
If calibration is unsupported or rejected, the solver keeps the estimate-based
R1 search and its existing SA allocation. Online mode may warm-start refits
after SA and each additional 500 FE, and replaces the fit only when held-out
validation improves.

The handout's information-perfect experiment on P-G-N reported Q=79.9 with
estimates and Q=95.5 when actual lengths were supplied. This is a one-seed
offline upper-bound experiment from the handout, not a result produced by the
solver and not evidence that CLH can recover every family.

## What is not proved locally
The five-seed public-instance average was 83.95 total and 96.90 stability for
R1, versus 79.35 and 90.15 for baseline. CLH-only averaged 84.64/96.39
(total/stability); CLH-online averaged 84.80/94.16. The in-process runner uses
the public `Problem` API and local Oracle; it can measure actual fitness, FE,
checkpoints, and feasibility. It does not exercise the official sandbox
protocol on this Windows host, and local public results do not establish
hidden-instance performance or global optimality.

## Oral-exam questions and answers

1. **What algorithm does the solver use?**  
   Constructive EDD/Min-Min-style heuristics seed simulated annealing. SA uses
   eligible-VM moves and queue-order 2-opt, then actual evaluator results guide
   a final local-search phase.

2. **Why is this hybrid suitable?**  
   Heuristics create sensible assignments quickly; SA explores beyond a single
   greedy schedule; 2-opt adjusts order on a VM without changing RAM
   feasibility; evaluator-guided search checks candidates against actual
   durations.

3. **What is `assign[i]`?**  
   The index of the VM that runs task `i`.

4. **How is queue order represented?**  
   Each VM has an ordered task list. Priorities are generated as ranks only
   when a candidate is submitted or returned.

5. **How is the initial temperature chosen?**  
   The solver samples 300 uphill deltas and divides their median by 1.2, giving
   an initial uphill acceptance probability near 30%.

6. **Why cool by elapsed CPU time?**  
   Candidate throughput changes with instance size and machine speed, so a
   fixed iteration schedule may not reach its final temperature before timeout.

7. **Does every SA iteration call the evaluator?**  
   No. SA uses the surrogate and incremental per-VM state. The evaluator is
   called in `submit()` on selected batches; each schedule in a batch uses one
   FE.

8. **What is the FE allocation by phase?**  
   One FE evaluates EDD first; up to four EDD neighbors and three alternative
   seeds are screened next. For supported CLH families, calibration then uses
   a family-specific probe target capped at 30% of total FE; up to 10% of that
   block is small incumbent-neighbor candidates, with the rest spent on mass
   reassignments. Every probe costs one FE, even if the fit is later rejected.
   SA proposals use zero FE, and the local phase submits up to 8 schedules for
   tight budgets or 16 for normal budgets per batch, subject to remaining FE
   and runtime.

9. **Why can the best surrogate schedule lose on actual fitness?**  
   Surrogate durations are estimates and can be biased per task. The evaluator
   uses actual durations, so ranking estimates cannot identify the actual
   winner perfectly.

10. **How does the incremental state save time?**  
    A move only copies/recomputes the queue(s) it changes. Rejected moves restore
    those queues and their prior component values; it avoids sorting all tasks
    and rescoring every VM for each proposal.

11. **How does 2-opt work here?**  
    It reverses a short contiguous segment in a single VM queue. Unlike TSP,
    it changes task execution order and SLA, not travel distance.

12. **What does Moore-Hodgson do, and why use `rho`?**

   It begins with EDD order and, when estimated completion exceeds a deadline,
   defers the longest estimated task. Since estimated durations can be
   optimistic, `rho` scales them pessimistically; candidate values are chosen
   by actual FE, not by assuming one scale is universally best.

13. **How is RAM feasibility maintained?**

    Relocation destinations come from `eligible_vms`. A swap is accepted only
    if each task is eligible on the other's VM. Order-only moves keep the same
    assignments.

14. **Is a cost cap a hard constraint?**

    No. When the instance defines one, over-cap cost adds the official penalty
    to the objective. The evaluator remains the authority on feasibility.

15. **What runtime limits are enforced?**

    The solver guards at 88% of CPU and 82% of wall time, leaving margin for
    output and harness overhead. Local FE-delay emulation is approximate.

16. **Is the returned schedule guaranteed optimal?**
    No. It is the best feasible schedule evaluated before the budget or time
    guard stops the heuristic. A better schedule may exist.

17. **How does v3 calibration use evaluation budget safely?**
    It evaluates a capped set of probe schedules, fits corrections without
    further evaluator calls, and tests the fit on held-out probes. A rejected
    or unsupported fit leaves the original estimate-based search in place.
    Online refits are optional, occur only after additional FE have arrived,
    and must improve the held-out validation score to replace the current fit.

18. **Why use mass-reassignment probes?**
    They vary each task's VM and load context across many schedules, providing
    more independent information than repeatedly changing one neighbor of a
    single schedule. A small, separately capped neighbor block also supplies
    early candidate schedules for the efficiency checkpoints.

19. **Why use both a prior and held-out validation?**
    A scalar fitness observation does not uniquely determine every task's
    duration correction. The Gaussian prior regularizes underdetermined fits;
    the holdout detects corrections that fail to predict unseen probe fitness,
    and selects a shrink factor before the correction is used.

20. **When is calibration disabled or rejected?**
    It is skipped for unvalidated families, insufficient probe/CPU budget, or
    runtime guards. It is rejected when the validation improvement is below
    threshold or too few probes complete. In each case the solver keeps the
    estimate-based R1 search rather than trusting an unsupported fit.

21. **What does efficiency score E measure?**
    It averages actual schedule quality at the 10%, 25%, and 50% FE checkpoints.
    Therefore a late improvement in final Q does not erase weak early
    checkpoints; CLH spends part of its FE budget on probes, so early
    incumbent-neighbor candidates are evaluated before broad reassignments.

## AI-use declaration

Copilot assisted with interpreting the handout, implementing and testing the
optional CLH experiments, and documenting local results. The team must be able
to explain the model assumptions, analytic gradient, fallback gates, and
measured limitations; AI assistance is not evidence that the solver is optimal
or that the official judge protocol was tested.
