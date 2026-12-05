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
4. **`_random_move`, `_apply_move`, `_undo_move`** implement relocation, a
   RAM-safe cross-VM swap, short 2-opt reversal, adjacent swap, and small
   Or-opt. Only affected queue copies and component values are kept in the
   undo record.
5. **`_urgent_tasks`** precomputes the urgent task subset once. `_scenario_lengths`
   creates optional fixed duration scenarios for the P5 experiment; production
   defaults to the original estimate only.
6. **`solve` initial phase** evaluates EDD first, screens a small EDD
   neighborhood, and evaluates up to three alternative heuristic seeds.
   It starts SA from the best seed under the selected surrogate objective.
7. **SA calibration and loop** sample 300 moves for uphill deltas, set
   `T0=median/1.2`, and cool geometrically to `0.02*T0` according to elapsed
   CPU time. SA acceptance compares the same raw surrogate objective on both
   sides. It does not call the evaluator on every proposal.
8. **Evaluator call site:** `submit()` invokes `evaluate(schedules)`. Each
   schedule costs one FE, regardless of batch size. `evaluated` stores
   per-VM queue-order keys so the same schedule is not resubmitted.
9. **Evaluator-guided local search** uses remaining time to sample 200
   candidates for tight budgets or 120 for normal budgets around the best
   actual schedule. It evaluates up to 8 or 16 candidates: the best surrogate
   candidates plus random exploration.
10. **Runtime guards and return:** search stops at 88% CPU or 82% wall time.
    The returned schedule is the best feasible schedule observed through
    evaluator results (or the SDK's best schedule if a budget exception occurs).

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
- P5's fixed lognormal scenarios and P6's extra SLA weight are experiments, not
  production defaults unless multi-seed score evidence supports them.
- Five-feature residual regression was removed: it had weak, uncontrolled
  ablation evidence and added ranking instability.
- A 5 ms/FE delay in `run_all.py` is an explicit overhead model. It is not a
  guarantee that the server judge has exactly that latency.

## What is not proved locally
The in-process runner uses the public `Problem` API and local Oracle; it can
measure actual fitness, FE, checkpoints, and feasibility. It does not exercise
the official sandbox protocol on this Windows host, and local public results
do not establish hidden-instance performance or global optimality.

## 15 oral-exam questions and answers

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
   One FE evaluates EDD first, up to four screen EDD neighbors and up to three
   alternative seeds are evaluated next. SA proposals use zero FE. The local
   phase submits up to 8 schedules for tight budgets or 16 for normal budgets
   per batch, subject to remaining FE and runtime.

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

12. **How is RAM feasibility maintained?**  
    Relocation destinations come from `eligible_vms`. A swap is accepted only
    if each task is eligible on the other's VM. Order-only moves keep the same
    assignments.

13. **Is a cost cap a hard constraint?**  
    No. When the instance defines one, over-cap cost adds the official penalty
    to the objective. The evaluator remains the authority on feasibility.

14. **What runtime limits are enforced?**  
    The solver guards at 88% of CPU and 82% of wall time, leaving margin for
    output and harness overhead. Local FE-delay emulation is approximate.

15. **Is the returned schedule guaranteed optimal?**  
    No. It is the best feasible schedule evaluated before the budget or time
    guard stops the heuristic. A better schedule may exist.
