# Strategy card — Hybrid Simulated Annealing + 2-Opt (SOKA)

## Core method
The solver is a hybrid of constructive scheduling heuristics, simulated
annealing (SA), 2-opt queue reversals, Moore-Hodgson (MH) queue repair, and
evaluator-guided local search.
EDD-MCT is evaluated first. Min-Min and long-job, slack, and cost-aware
dispatching schedules provide diverse seeds. SA starts from the best seed under
the current surrogate objective and explores eligible-VM relocation, RAM-safe
cross-VM swaps, short queue reversals, adjacent swaps, and small Or-opt moves.
With the adopted R1 defaults, it also considers MH repairs: on a selected VM,
EDD order is repaired by deferring the longest estimated job whenever the
estimated schedule misses a due date. A pessimism factor `rho` scales estimated
durations; the solver compares `rho` values 1.0, 1.15, 1.3, and 1.5 using
actual evaluator fitness, then uses the best one to reorder seeds and generate
repairs. The MH single-machine result is an approximation for a multi-core VM,
not an optimality guarantee for the full scheduling problem.

The SA initial temperature is measured from 300 sampled uphill changes:
`T0 = median(uphill_delta) / 1.2`. Geometric cooling is based on elapsed CPU
time over the SA phase, ending at `0.02*T0`; acceptance uses the same raw
surrogate objective for both states. SA has a nominal 45% CPU allocation; if
initialization overruns that window, its deadline shifts later while the total
88% CPU guard remains in force. Remaining time is used for candidate batches
selected around the best actual evaluator result.

## Incremental state and evaluator budget
`ScheduleState` keeps an assignment, ordered task queues per VM, and per-VM
fitness components. A proposed move copies/saves only affected queues and
recomputes those VMs' components; rejected moves restore that small undo record.
Priorities and the duplicate key are materialized only for candidates sent to
the evaluator. The selected candidate batch combines top surrogate-ranked
neighbors with random neighbors, because estimated durations are noisy.

The evaluator is called only by `submit()`. EDD is the first FE. A short EDD
neighborhood and the best three dispatching alternatives are tested next.
During the SA phase, proposals use no FE. In the remaining local-search phase,
each iteration samples up to 200 neighbors for tight budgets or 120 for normal
budgets, then submits up to 8 or 16 candidates respectively (best ranked plus
random exploration). The tight tier spends more remaining CPU screening a
smaller FE budget, while the normal tier limits screening overhead. Each
submitted schedule consumes one FE; duplicate queue orders are filtered before
submission. The solver returns the best feasible schedule observed by the
actual evaluator.

Optional experiments in `run_all.py` include reducing SA to 12% of remaining
CPU (`r2`), evaluator-guided Metropolis/ILS (`r4`), and the analytic risk
objective (`r5`). The five-seed gate adopted R1 only: R2 gained just 0.47 total
points over R1, and R4 scored 1.79 points lower; R5 was consequently skipped.
Scenario noise (`p5`), extra SLA weight (`p6`), and the learned residual model
are not enabled by default.

## Constraints and objective
- **RAM:** seed construction and relocation use `problem.eligible_vms(i)`;
  cross-VM swaps check both tasks' new VMs. Queue-only operators do not change
  assignments.
- **Deadline/SLA:** EDD and slack seeds, urgent-task relocation, and queue
  operators focus on deadlines. Queue choice favors VMs with late tasks under
  the surrogate; 2-opt reversals are short (2–8 tasks). SLA remains part of
  the instance-weighted fitness. The optional P6 weight is experimental.
- **Cost cap / global deadline:** penalty terms are included when the public
  instance defines those caps. Penalties do not imply hard feasibility.
- **Fitness:** makespan, cost, imbalance, response time (when weighted),
  deadline SLA, and cap penalties follow the public instance weights and
  bounds. The true evaluator result, not a surrogate score, selects the final
  incumbent.

## Runtime and validation
The solver uses both CPU and wall-clock guards: at most 88% of `cpu_limit_s`
and 82% of `time_limit_s`. The v2 sweep emulates task-scaled FE delay; it is
an approximation, not a measurement of every judge environment.
`run_all.py` uses the public `Problem` API and local Oracle in-process. It can
verify feasibility and actual fitness, but does not verify the official
subprocess/sandbox protocol on Windows.

The algorithm is stochastic and heuristic; it has no global-optimum guarantee.
Five-seed public-instance results improved from 79.35 to 83.95 total points
and from 90.15 to 96.90 stability for R1 versus baseline. This is not a
guarantee on hidden instances or the unavailable H-* graded set. The local
runner uses the Oracle in-process and does not validate the official judge
subprocess protocol on Windows.

## AI-use declaration
Copilot assisted with reading the kit and handout, designing and implementing
the search, debugging, and running/documenting experiments. The team must review
and understand the move operators, incremental fitness, temperature schedule,
FE use, and constraint checks before explaining the code in an oral exam.
