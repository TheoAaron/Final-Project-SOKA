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

The optional calibrated length heuristic (CLH) fits task-duration corrections
from actual fitness on a bounded set of probe schedules and checks them on
held-out probes. V4 fits only the K longest estimated tasks, with K determined
by the FE and wall-time probe caps. The five-seed sweep improved total score by
1.14 points over R1, but stability fell by 10.79 points (the allowed loss is
3.0), so CLH remains experimental and `use_clh=False` remains the default.
CLH is no longer family-gated; insufficient budget, runtime, or failed
validation leaves the original estimate-based search in place. The handout's
information-perfect P-G-N experiment reported Q=79.9 using estimates and
Q=95.5 with actual task lengths supplied. This one-seed offline result shows
the potential impact of duration uncertainty, not a result or guarantee of
task-level calibration.

The fit minimizes normalized probe-fitness residuals with `sigma_n=1.5e-3` plus
the Gaussian prior `sum(e_i^2 / 0.35^2)`, where
`L_i=est_i*(1+e_i)`. A vectorized analytic Jacobian covers smooth cost,
makespan, tardiness, and imbalance effects; the discrete late-task count is
omitted from the derivative. Damped Levenberg-Marquardt, 15% held-out
validation, and shrink selection prevent an unvalidated correction from
replacing the estimate-only model.

V4 sparsifies the parameter vector: rank tasks by estimated length, select
`K=floor(N/2)` largest tasks, and leave the other relative errors at zero.
Probe count is bounded by 25% of FE and 20% of the wall limit divided by
estimated evaluator latency; task changes favor the selected top-K set. The
normal equations are solved with
preconditioned conjugate gradients rather than a dense K-by-K solve, keeping
the fit bounded as the selected set grows. The optional regret-2 LNS destroys
up to eight tasks from one or two heavily loaded VMs and reinserts them by
largest best-vs-second-best eligible-VM regret, with Moore-Hodgson queue repair.
Its generation budget is split between rare SA proposals and evaluator-guided
candidates so SA cannot consume the entire budget before operator feedback is
measured. In evaluator-guided search, its probability is adapted from observed
FE improvements, with a 5% minimum share. It is not enabled by default unless
controlled ablations support it. The one-seed perfect-information board found
LNS without 2-opt matched or beat R1 on 2/6 instances; LNS with 2-opt improved
3/6 with mean delta +0.35. Neither met its adoption gate, so retain R1+2-opt.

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
Scenario noise (`p5`), extra SLA weight (`p6`), and the legacy five-feature
residual regression are not enabled by default. CLH remains behind an explicit
option because its v4 stability gate failed.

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
and 82% of `time_limit_s`. The local v4 sweep emulates task-scaled FE delay;
it is an approximation, not a measurement of every judge environment.
`run_all.py` uses the public `Problem` API and local Oracle in-process. It can
verify feasibility and actual fitness, but does not verify the official
subprocess/sandbox protocol on Windows.

The algorithm is stochastic and heuristic; it has no global-optimum guarantee.
Five-seed public-instance results improved from 79.35 to 83.95 total points
and from 90.15 to 96.90 stability for R1 versus baseline. V4 sparse CLH reached
85.09 total (+1.14) but stability fell to 86.11 (-10.79 versus R1), beyond the
maximum allowed 3-point drop; R1 therefore remains default. These are not
guarantees on hidden instances or the unavailable H-* graded set. The local
runner uses the Oracle in-process and does not validate the official judge
subprocess protocol on Windows.

## AI-use declaration
Copilot assisted with reading the kit and handout, designing and implementing
the search, debugging, and running/documenting experiments. The team must review
and understand the move operators, incremental fitness, temperature schedule,
FE use, and constraint checks before explaining the code in an oral exam.
