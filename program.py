"""Hybrid simulated annealing + 2-opt solver for the SOKA task scheduler."""
from __future__ import annotations

import math
import heapq
import sys
import time
from array import array

from soka_sdk import BudgetExhausted, run


def _queues(assign, prio, m):
    queues = [[] for _ in range(m)]
    for i, vm in enumerate(assign):
        queues[vm].append(i)
    for row in queues:
        row.sort(key=lambda i: (prio[i], i))
    return queues


def _set_queue_priority(prio, queue):
    for rank, task in enumerate(queue):
        prio[task] = rank


def _normalize(assign, prio, m):
    assign, prio = list(assign), list(prio)
    for queue in _queues(assign, prio, m):
        _set_queue_priority(prio, queue)
    return assign, prio


def _key(assign, prio, m):
    a, p = _normalize(assign, prio, m)
    # Compact exact keys keep the per-CPU search cache small at 1,000 tasks.
    return bytes(a) + array("H", p).tobytes()


class DeltaSurrogate:
    """Cache per-VM fitness parts so a move only resimulates its affected VMs."""

    def __init__(self, problem, assign, prio, parts=None):
        self.problem = problem
        self.assign = assign
        self.prio = prio
        self.parts = parts if parts is not None else [
            self._vm_parts(vm) for vm in range(problem.m)
        ]
        self.fitness = self._combine(self.parts)

    def _vm_parts(self, vm, assign=None, prio=None):
        problem = self.problem
        assignment = self.assign if assign is None else assign
        priorities = self.prio if prio is None else prio
        tasks = [i for i, assigned in enumerate(assignment) if assigned == vm]
        tasks.sort(key=lambda i: (priorities[i], i))
        free = [0.0] * problem.pes[vm]
        busy = cost = finish_sum = tardiness = 0.0
        late_count = 0
        for task in tasks:
            duration = problem.est_length[task] / problem.mips[vm]
            core = free.index(min(free))
            free[core] += duration
            finish = free[core]
            busy += duration
            cost += duration * problem.rate[vm]
            finish_sum += finish
            if problem.deadline is not None:
                lateness = finish - problem.deadline[task]
                tardiness += max(0.0, lateness)
                late_count += lateness > 0.05
        return (
            max(free, default=0.0),
            busy / problem.pes[vm],
            cost,
            finish_sum,
            tardiness,
            late_count,
        )

    def updated(self, assign, prio, affected_vms):
        parts = list(self.parts)
        next_assign, next_prio = list(assign), list(prio)
        for vm in affected_vms:
            parts[vm] = self._vm_parts(vm, next_assign, next_prio)
        return DeltaSurrogate(self.problem, next_assign, next_prio, parts)

    def _combine(self, parts):
        problem = self.problem
        completions = [part[0] for part in parts]
        loads = [part[1] for part in parts]
        makespan = max(completions, default=0.0)
        cost = sum(part[2] for part in parts)
        mean_load = sum(loads) / problem.m
        imbalance = (
            (max(loads) - min(loads)) / mean_load if mean_load > 0 else 0.0
        )
        weights = problem.weights
        bounds = problem.bounds
        fitness = (
            weights["makespan"] * makespan / bounds["makespan_norm"]
            + weights["cost"] * cost / bounds["cost_norm"]
            + weights["imbalance"] * imbalance
        )
        finish_sum = sum(part[3] for part in parts)
        if weights.get("response", 0.0):
            fitness += (
                weights["response"] * finish_sum / problem.n
                / bounds["makespan_norm"]
            )
        if problem.deadline is not None and weights.get("sla", 0.0):
            sla = (
                sum(part[4] for part in parts) / problem.n / bounds["makespan_norm"]
                + sum(part[5] for part in parts) / problem.n
            )
            fitness += weights["sla"] * sla
        penalty = 0.0
        deadline_cap = problem.constraints.get("deadline_s")
        cost_cap = problem.constraints.get("cost_max")
        if deadline_cap:
            penalty += max(0.0, makespan - deadline_cap) / deadline_cap
        if cost_cap:
            penalty += max(0.0, cost - cost_cap) / cost_cap
        return fitness + weights.get("lambda", 3.0) * penalty


def _edd_mct(problem):
    """EDD dispatching is a safe, explainable seed and the first evaluated schedule."""
    free = [[0.0] * problem.pes[j] for j in range(problem.m)]
    order = sorted(
        range(problem.n),
        key=lambda i: (problem.deadline[i] if problem.deadline is not None else i, i),
    )
    assign = [0] * problem.n
    for task in order:
        best_vm, best_finish = None, math.inf
        for vm in problem.eligible_vms(task):
            duration = problem.est_length[task] / problem.mips[vm]
            finish = min(free[vm]) + duration
            if finish < best_finish:
                best_vm, best_finish = vm, finish
        core = free[best_vm].index(min(free[best_vm]))
        free[best_vm][core] = best_finish
        assign[task] = best_vm
    prio = list(problem.deadline) if problem.deadline is not None else list(range(problem.n))
    return _normalize(assign, prio, problem.m)


def _min_min(problem):
    """Lazy-heap Min-Min placement with EDD priorities after placement."""
    free = [[0.0] * problem.pes[vm] for vm in range(problem.m)]
    remaining = set(range(problem.n))
    versions = [0] * problem.n
    assign = [-1] * problem.n
    heap = []

    def earliest(task):
        best = (math.inf, -1, -1)
        for vm in problem.eligible_vms(task):
            core = min(range(len(free[vm])), key=free[vm].__getitem__)
            finish = free[vm][core] + problem.est_length[task] / problem.mips[vm]
            if finish < best[0]:
                best = (finish, vm, core)
        return best

    for task in range(problem.n):
        finish, vm, core = earliest(task)
        heapq.heappush(heap, (finish, task, versions[task], vm, core))

    while remaining:
        old_finish, task, version, _, _ = heapq.heappop(heap)
        if task not in remaining or version != versions[task]:
            continue
        finish, vm, core = earliest(task)
        if finish > old_finish + 1e-12:
            versions[task] += 1
            heapq.heappush(heap, (finish, task, versions[task], vm, core))
            continue
        assign[task] = vm
        free[vm][core] = finish
        remaining.remove(task)

    prio = list(problem.deadline) if problem.deadline is not None else list(range(problem.n))
    return _normalize(assign, prio, problem.m)


def _greedy_variant(problem, mode):
    """Build deterministic alternatives to seed the annealer from different priorities."""
    n, m = problem.n, problem.m
    free = [[0.0] * problem.pes[j] for j in range(m)]
    assign = [-1] * n
    deadline = problem.deadline
    min_duration = [
        min(problem.est_length[i] / problem.mips[j] for j in problem.eligible_vms(i))
        for i in range(n)
    ]
    if mode == "long":
        order = sorted(range(n), key=lambda i: (-min_duration[i], i))
    elif mode == "slack" and deadline is not None:
        order = sorted(range(n), key=lambda i: (deadline[i] - min_duration[i], i))
    else:
        order = sorted(range(n), key=lambda i: (-(min_duration[i] / max(deadline[i], 1.0)
                                                    if deadline is not None else min_duration[i]), i))

    for task in order:
        choices = []
        for vm in problem.eligible_vms(task):
            duration = problem.est_length[task] / problem.mips[vm]
            core = min(range(len(free[vm])), key=free[vm].__getitem__)
            finish = free[vm][core] + duration
            cost = duration * problem.rate[vm]
            if mode == "cost":
                # Put the cost contribution in makespan units to balance the two
                # terms using the instance's actual fitness weights and bounds.
                value = finish + (
                    problem.weights["cost"] / problem.weights["makespan"]
                    * cost / problem.bounds["cost_norm"]
                    * problem.bounds["makespan_norm"]
                )
            else:
                value = finish
            choices.append((value, finish, vm, core))
        _, finish, vm, core = min(choices)
        free[vm][core] = finish
        assign[task] = vm
    prio = list(deadline) if deadline is not None else list(range(n))
    return _normalize(assign, prio, m)


def _pick_task(problem, rng):
    """Bias relocation toward long or urgent tasks but retain broad exploration."""
    if rng.random() < 0.35:
        return rng.randrange(problem.n)
    if problem.deadline is None:
        return max(range(problem.n), key=lambda i: problem.est_length[i]) if rng.random() < 0.5 \
            else rng.randrange(problem.n)
    urgent = sorted(
        range(problem.n),
        key=lambda i: problem.deadline[i] / max(problem.est_length[i], 1.0),
    )[:max(1, problem.n // 8)]
    return rng.choice(urgent)


def _neighbor(problem, assign, prio, rng):
    a, p = list(assign), list(prio)
    move = rng.random()
    if move < 0.62:
        task = _pick_task(problem, rng)
        targets = [vm for vm in problem.eligible_vms(task) if vm != a[task]]
        if targets:
            old_vm = a[task]
            a[task] = rng.choice(targets)
            return _normalize(a, p, problem.m), (old_vm, a[task])
    elif move < 0.78:
        first = rng.randrange(problem.n)
        candidates = [
            second for second in range(problem.n)
            if a[first] != a[second]
            and problem.eligible(first, a[second])
            and problem.eligible(second, a[first])
        ]
        if candidates:
            second = rng.choice(candidates)
            affected = (a[first], a[second])
            a[first], a[second] = a[second], a[first]
            return _normalize(a, p, problem.m), affected

    # 2-opt reverses one contiguous section of a single VM queue. This changes
    # completion times for deadline-sensitive tasks without changing feasibility.
    queues = _queues(a, p, problem.m)
    eligible_queues = [vm for vm, queue in enumerate(queues) if len(queue) >= 2]
    affected = ()
    if eligible_queues:
        vm = rng.choice(eligible_queues)
        affected = (vm,)
        queue = queues[vm]
        left = rng.randrange(len(queue) - 1)
        right = rng.randrange(left + 1, len(queue))
        queue[left:right + 1] = reversed(queue[left:right + 1])
        _set_queue_priority(p, queue)
    return _normalize(a, p, problem.m), affected


def _features(problem, assign, surrogate, long_ids):
    """Compact schedule descriptors let evaluator residuals correct surrogate ranking."""
    bucket_work = [0.0, 0.0, 0.0, 0.0]
    long_fast = long_total = 0.0
    for task, vm in enumerate(assign):
        machine = problem.vms[vm]
        kind = machine.get("type", "")
        bucket = {"SMALL": 0, "MEDIUM": 1, "LARGE": 2, "XLARGE": 3}.get(kind, 1)
        work = problem.est_length[task] / problem.mips[vm]
        bucket_work[bucket] += work
        if task in long_ids:
            long_total += work
            if problem.mips[vm] >= 1000:
                long_fast += work
    scale = max(sum(bucket_work), 1e-12)
    fast_work = (bucket_work[2] + bucket_work[3]) / scale
    xl_work = bucket_work[3] / scale
    long_fast_share = long_fast / long_total if long_total else 0.0
    return (1.0, surrogate, fast_work, xl_work, long_fast_share)


def _solve_linear(matrix, vector):
    """Small pivoted Gaussian elimination for the five-parameter residual fit."""
    size = len(vector)
    augmented = [list(matrix[row]) + [vector[row]] for row in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            return None
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        for j in range(col, size + 1):
            augmented[col][j] /= divisor
        for row in range(size):
            if row == col:
                continue
            factor = augmented[row][col]
            for j in range(col, size + 1):
                augmented[row][j] -= factor * augmented[col][j]
    return [augmented[row][size] for row in range(size)]


class ResidualModel:
    """Learn a conservative actual-minus-surrogate correction from spent FE."""

    def __init__(self):
        self.samples = []
        self.coefficients = None

    def observe(self, features, predicted, actual):
        self.samples.append((features, actual - predicted))
        if len(self.samples) < 6:
            return
        size = len(features)
        matrix = [[0.0] * size for _ in range(size)]
        vector = [0.0] * size
        for row, residual in self.samples:
            for i in range(size):
                vector[i] += row[i] * residual
                for j in range(size):
                    matrix[i][j] += row[i] * row[j]
        # Shrink uncertain coefficients toward zero; the intercept is left free.
        for i in range(1, size):
            matrix[i][i] += 4.0
        self.coefficients = _solve_linear(matrix, vector)

    def predict(self, features, surrogate):
        if self.coefficients is None:
            return surrogate
        correction = sum(a * b for a, b in zip(self.coefficients, features))
        return surrogate + max(-0.25 * max(surrogate, 0.1),
                               min(0.25 * max(surrogate, 0.1), correction))


def solve(problem, evaluate, rng):
    start = time.process_time()
    cpu_deadline = start + 0.86 * problem.cpu_limit_s
    surrogate_cache = {}
    feature_cache = {}
    evaluated = set()
    best_actual = None
    best_actual_f = math.inf
    best_actual_state = None
    model = ResidualModel()
    long_ids = set(sorted(
        range(problem.n), key=lambda i: problem.est_length[i], reverse=True
    )[:max(1, problem.n // 10)])

    def score(schedule, base_state=None, affected_vms=()):
        a, p = schedule
        key = _key(a, p, problem.m)
        if base_state is None:
            state = DeltaSurrogate(problem, a, p)
        else:
            state = base_state.updated(a, p, affected_vms)
        value = surrogate_cache.setdefault(key, state.fitness)
        if key not in feature_cache:
            feature_cache[key] = _features(problem, a, value, long_ids)
        features = feature_cache[key]
        return model.predict(features, value), value, features, key, state

    def submit(schedules):
        nonlocal best_actual, best_actual_f, best_actual_state
        fresh = []
        fresh_info = []
        for candidate in schedules:
            a, p = _normalize(candidate[0], candidate[1], problem.m)
            key = _key(a, p, problem.m)
            if key in evaluated or key in {entry[0] for entry in fresh_info}:
                continue
            surrogate_value = surrogate_cache.get(key)
            if surrogate_value is None:
                surrogate_value = problem.surrogate(a, p)
                surrogate_cache[key] = surrogate_value
            if key not in feature_cache:
                feature_cache[key] = _features(problem, a, surrogate_value, long_ids)
            features = feature_cache[key]
            fresh.append((a, p))
            fresh_info.append((key, surrogate_value, features))
            if len(fresh) >= min(32, evaluate.remaining):
                break
        if not fresh or evaluate.remaining <= 0:
            return
        try:
            results = evaluate(fresh)
        except BudgetExhausted:
            # Any completed evaluations are retained by the SDK even if a batch
            # crosses the budget boundary.
            for key, surrogate_value, features in fresh_info:
                evaluated.add(key)
            if evaluate.best is not None and evaluate.best_fitness < best_actual_f:
                best_actual_f = evaluate.best_fitness
                best_actual = evaluate.best
                best_actual_state = DeltaSurrogate(problem, *best_actual)
            return
        for candidate, result, (key, surrogate_value, features) in zip(fresh, results, fresh_info):
            evaluated.add(key)
            if result.feasible and result.fitness is not None:
                model.observe(features, surrogate_value, result.fitness)
                if result.fitness < best_actual_f:
                    best_actual_f = result.fitness
                    best_actual = (list(candidate[0]), list(candidate[1]))
                    best_actual_state = DeltaSurrogate(problem, *best_actual)

    initial = _edd_mct(problem)
    initial_state = DeltaSurrogate(problem, *initial)
    if evaluate.remaining > 0:
        submit([initial])

    # A short, screened EDD neighborhood is valuable when task estimates are
    # biased: keep the hand-built seed but let a few actual FEs test its local
    # alternatives before spending budget on wider exploration.
    initial_pool = []
    for _ in range(72):
        candidate, affected = _neighbor(problem, initial[0], initial[1], rng)
        ranked, _, _, _, _ = score(candidate, initial_state, affected)
        initial_pool.append((ranked, candidate))
    initial_pool.sort(key=lambda item: item[0])
    submit([item[1] for item in initial_pool[:min(4, evaluate.remaining)]])

    # Keep EDD as the first FE for early best-so-far quality, then spend a few
    # early FE on structurally different dispatching heuristics.
    seeds = [
        _min_min(problem),
        _greedy_variant(problem, "long"),
        _greedy_variant(problem, "slack"),
        _greedy_variant(problem, "cost"),
    ]
    seeds.sort(key=lambda item: score(item)[0])
    submit(seeds[:min(3, evaluate.remaining)])

    current = initial
    current_state = initial_state
    current_rank = score(current)[0]
    temperature_start = max(0.004, 0.018 * max(abs(current_rank), 0.5))
    portfolio = {}
    iterations = 0
    batch_period = 40
    batch_size = 8 if evaluate.budget >= 5000 else 4
    portfolio_limit = max(64, batch_size * 16)

    while evaluate.remaining > 0 and time.process_time() < cpu_deadline:
        proposal, affected = _neighbor(problem, current[0], current[1], rng)
        rank, raw_score, features, key, proposal_state = score(
            proposal, current_state, affected
        )
        iterations += 1
        if key not in evaluated:
            old = portfolio.get(key)
            if old is None or rank < old[0]:
                portfolio[key] = (rank, proposal, raw_score, features)

        progress = min(1.0, iterations / max(1000, 18 * problem.n))
        temperature = max(temperature_start * (1.0 - progress) ** 2, 0.00015)
        delta = rank - current_rank
        if delta <= 0 or rng.random() < math.exp(-min(delta / temperature, 60.0)):
            current, current_rank = proposal, rank
            current_state = proposal_state

        # Small FE batches make good solutions visible early and periodically
        # recalibrate which part of the surrogate is most predictive.
        if iterations % batch_period == 0:
            portfolio_ranked = sorted(
                [
                    (
                        model.predict(row[3], row[2]),
                        row,
                    )
                    for row in portfolio.values()
                ],
                key=lambda item: item[0],
            )
            batch = [item[1][1] for item in portfolio_ranked[:batch_size]]
            if best_actual is not None and best_actual_state is not None \
                    and evaluate.remaining > len(batch):
                local_pool = []
                for _ in range(24):
                    candidate, affected = _neighbor(
                        problem, best_actual[0], best_actual[1], rng
                    )
                    local_rank, _, _, _, _ = score(
                        candidate, best_actual_state, affected
                    )
                    local_pool.append((local_rank, candidate))
                local_pool.sort(key=lambda item: item[0])
                batch.extend(
                    item[1] for item in local_pool[:min(2, evaluate.remaining - len(batch))]
                )
            if batch:
                submit(batch)
                portfolio = {
                    _key(item[1][1][0], item[1][1][1], problem.m): item[1]
                    for item in portfolio_ranked[batch_size:portfolio_limit]
                }
            if time.process_time() >= cpu_deadline:
                break

    if best_actual is not None:
        print(
            f"[hybrid-sa-2opt] FE={evaluate.used}/{evaluate.budget}, "
            f"best_actual={best_actual_f:.8g}, surrogate_candidates={len(surrogate_cache)}, "
            f"iterations={iterations}, calibration_samples={len(model.samples)}",
            file=sys.stderr,
        )
        return best_actual
    return initial


if __name__ == "__main__":
    run(solve)
