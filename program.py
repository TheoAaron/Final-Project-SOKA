"""Hybrid simulated annealing + 2-opt solver for the SOKA task scheduler."""
from __future__ import annotations

import math
import heapq
import statistics
import sys
import time

from soka_sdk import BudgetExhausted, run


EXPERIMENT_OPTIONS = {
    "noise_scenarios": 0,
    "sla_extra_weight": 0.0,
    "disable_two_opt": False,
    "use_moore_hodgson": True,
    "sa_fraction": 0.45,
    "evaluator_ils": False,
    "risk_sigma": 0.0,
    "risk_kappa": 1.0,
}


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


class ScheduleState:
    """Keep ordered VM queues so a move only recomputes the queues it changes."""

    def __init__(
        self, problem, assign, prio=None, lengths=None, extra_sla_weight=0.0,
        risk_sigma=0.0, risk_kappa=1.0,
    ):
        self.problem = problem
        self.assign = list(assign)
        if prio is None:
            self.queues = [[] for _ in range(problem.m)]
            for task, vm in enumerate(self.assign):
                self.queues[vm].append(task)
        else:
            self.queues = _queues(self.assign, prio, problem.m)
        self.lengths = lengths or [problem.est_length]
        self.extra_sla_weight = extra_sla_weight
        self.risk_sigma = risk_sigma
        self.risk_kappa = risk_kappa
        self.parts = [
            [self._vm_parts(vm, self.queues[vm], scenario) for vm in range(problem.m)]
            for scenario in self.lengths
        ]
        self.fitnesses = []
        self.sla_values = []
        self.objective = 0.0
        self._combine()

    def _vm_parts(self, vm, queue, lengths):
        problem = self.problem
        free = [0.0] * problem.pes[vm]
        variances = [0.0] * problem.pes[vm]
        busy = cost = finish_sum = tardiness = 0.0
        late_count = 0.0
        late_tasks = []
        for task in queue:
            duration = lengths[task] / problem.mips[vm]
            core = free.index(min(free))
            free[core] += duration
            finish = free[core]
            variance = 0.0
            if self.risk_sigma > 0.0:
                variances[core] += (self.risk_sigma * duration) ** 2
                variance = variances[core]
            busy += duration
            cost += duration * problem.rate[vm]
            finish_sum += finish
            if problem.deadline is not None:
                lateness = finish - problem.deadline[task]
                if variance > 0.0:
                    std = math.sqrt(variance)
                    z = lateness / std
                    probability = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
                    density = math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)
                    late_count += probability
                    tardiness += std * (density + z * probability)
                    if probability > 0.5:
                        late_tasks.append(task)
                else:
                    tardiness += max(0.0, lateness)
                    if lateness > 0.05:
                        late_count += 1.0
                        late_tasks.append(task)
        makespan = max(
            (finish + self.risk_kappa * math.sqrt(variance)
             for finish, variance in zip(free, variances)),
            default=0.0,
        )
        return (
            makespan,
            busy / problem.pes[vm],
            cost,
            finish_sum,
            tardiness,
            late_count,
            tuple(late_tasks),
        )

    def _combine_scenario(self, parts):
        problem = self.problem
        makespan = max((part[0] for part in parts), default=0.0)
        loads = [part[1] for part in parts]
        cost = sum(part[2] for part in parts)
        mean_load = sum(loads) / problem.m
        imbalance = (max(loads) - min(loads)) / mean_load if mean_load > 0 else 0.0
        finish_sum = sum(part[3] for part in parts)
        sla = 0.0
        weights = problem.weights
        bounds = problem.bounds
        fitness = (
            weights["makespan"] * makespan / bounds["makespan_norm"]
            + weights["cost"] * cost / bounds["cost_norm"]
            + weights["imbalance"] * imbalance
        )
        if weights.get("response", 0.0):
            fitness += weights["response"] * finish_sum / problem.n / bounds["makespan_norm"]
        if problem.deadline is not None:
            sla = (
                sum(part[4] for part in parts) / problem.n / bounds["makespan_norm"]
                + sum(part[5] for part in parts) / problem.n
            )
            if weights.get("sla", 0.0):
                fitness += weights["sla"] * sla
        penalty = 0.0
        deadline_cap = problem.constraints.get("deadline_s")
        cost_cap = problem.constraints.get("cost_max")
        if deadline_cap:
            penalty += max(0.0, makespan - deadline_cap) / deadline_cap
        if cost_cap:
            penalty += max(0.0, cost - cost_cap) / cost_cap
        fitness += weights.get("lambda", 3.0) * penalty
        return fitness, sla

    def _combine(self):
        values = [self._combine_scenario(parts) for parts in self.parts]
        self.fitnesses = [value[0] for value in values]
        self.sla_values = [value[1] for value in values]
        self.objective = sum(
            fitness + self.extra_sla_weight * sla
            for fitness, sla in values
        ) / len(values)

    @property
    def fitness(self):
        return self.fitnesses[0]

    def recompute(self, vms):
        for scenario_index, lengths in enumerate(self.lengths):
            for vm in vms:
                self.parts[scenario_index][vm] = self._vm_parts(
                    vm, self.queues[vm], lengths
                )
        self._combine()

    def clone(self):
        clone = object.__new__(ScheduleState)
        clone.problem = self.problem
        clone.assign = list(self.assign)
        clone.queues = [queue.copy() for queue in self.queues]
        clone.lengths = self.lengths
        clone.extra_sla_weight = self.extra_sla_weight
        clone.risk_sigma = self.risk_sigma
        clone.risk_kappa = self.risk_kappa
        clone.parts = [scenario.copy() for scenario in self.parts]
        clone.fitnesses = self.fitnesses.copy()
        clone.sla_values = self.sla_values.copy()
        clone.objective = self.objective
        return clone

    def schedule(self):
        prio = [0] * self.problem.n
        for queue in self.queues:
            for rank, task in enumerate(queue):
                prio[task] = rank
        return self.assign.copy(), prio

    def key(self):
        return tuple(tuple(queue) for queue in self.queues)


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


def _urgent_tasks(problem):
    """Precompute SLA-sensitive choices once; proposal generation must be cheap."""
    if problem.deadline is None:
        return list(range(problem.n))
    return sorted(
        range(problem.n),
        key=lambda i: problem.deadline[i] / max(problem.est_length[i], 1.0),
    )[:max(1, problem.n // 8)]


def _moore_hodgson_order(problem, tasks_on_vm, vm, rho):
    """EDD order with the longest estimated task deferred when a due date is missed."""
    if not tasks_on_vm:
        return []
    if problem.deadline is None:
        return list(tasks_on_vm)
    effective_speed = problem.mips[vm] * problem.pes[vm]
    ordered = sorted(tasks_on_vm, key=lambda task: (problem.deadline[task], task))
    kept = []
    longest_heap = []
    total = 0.0
    deferred = []
    for task in ordered:
        duration = rho * problem.est_length[task] / effective_speed
        kept.append(task)
        heapq.heappush(longest_heap, (-duration, task))
        total += duration
        if total > problem.deadline[task]:
            negative_duration, longest = heapq.heappop(longest_heap)
            total += negative_duration
            kept.remove(longest)
            deferred.append(longest)
    return kept + sorted(
        deferred, key=lambda task: (problem.deadline[task], task)
    )


def _mh_reordered_state(state, rho):
    candidate = state.clone()
    for vm, queue in enumerate(candidate.queues):
        candidate.queues[vm] = _moore_hodgson_order(
            candidate.problem, queue, vm, rho
        )
    candidate.recompute(range(candidate.problem.m))
    return candidate


def _random_move_for_operator(
    problem, state, rng, urgent, eligible_vms, operator, rho=None,
):
    if operator == "relocate":
        task = rng.choice(urgent) if problem.deadline is not None and rng.random() < 0.65 \
            else rng.randrange(problem.n)
        old_vm = state.assign[task]
        targets = [vm for vm in eligible_vms[task] if vm != old_vm]
        if not targets:
            return None
        new_vm = rng.choice(targets)
        return (
            "relocate", task, old_vm, state.queues[old_vm].index(task),
            new_vm, rng.randrange(len(state.queues[new_vm]) + 1),
        )
    if operator == "swap":
        for _ in range(16):
            first, second = rng.randrange(problem.n), rng.randrange(problem.n)
            vm_a, vm_b = state.assign[first], state.assign[second]
            if vm_a != vm_b and problem.eligible(first, vm_b) \
                    and problem.eligible(second, vm_a):
                return (
                    "swap", first, state.queues[vm_a].index(first), vm_a,
                    second, state.queues[vm_b].index(second), vm_b,
                )
        return None
    if operator == "mh_repair":
        if rho is None or problem.deadline is None:
            return None
        active = [vm for vm, queue in enumerate(state.queues) if len(queue) >= 2]
        if not active:
            return None
        vm = rng.choice(active)
        repaired = _moore_hodgson_order(problem, state.queues[vm], vm, rho)
        if repaired == state.queues[vm]:
            return None
        return ("mh_repair", vm, repaired)

    active = [vm for vm, queue in enumerate(state.queues) if len(queue) >= 2]
    if not active:
        return None
    late_vms = [
        vm for vm in active
        if state.parts[0][vm][5] > 0 and state.parts[0][vm][6]
    ]
    vm = rng.choice(late_vms if late_vms and rng.random() < 0.75 else active)
    queue = state.queues[vm]
    if operator == "reverse":
        length = rng.randint(2, min(8, len(queue)))
        if late_vms and vm in late_vms:
            late_pos = queue.index(rng.choice(state.parts[0][vm][6]))
            left = max(0, min(len(queue) - length, late_pos - rng.randrange(length)))
        else:
            left = rng.randrange(len(queue) - length + 1)
        return ("reverse", vm, left, left + length)
    if operator == "adjacent":
        return ("adjacent", vm, rng.randrange(len(queue) - 1))
    source, target = rng.sample(range(len(queue)), 2)
    return ("or_opt", vm, source, target)


def _random_move(
    problem, state, rng, urgent, eligible_vms=None, directed=True, disable_two_opt=False
):
    move_roll = rng.random()
    if move_roll < (0.72 if disable_two_opt else 0.52):
        task = rng.choice(urgent) if problem.deadline is not None and rng.random() >= 0.35 \
            else rng.randrange(problem.n)
        old_vm = state.assign[task]
        eligible = eligible_vms[task] if eligible_vms is not None \
            else problem.eligible_vms(task)
        targets = [vm for vm in eligible if vm != old_vm]
        if targets:
            old_pos = state.queues[old_vm].index(task)
            new_vm = rng.choice(targets)
            insert_at = min(old_pos, len(state.queues[new_vm])) if disable_two_opt \
                else rng.randrange(len(state.queues[new_vm]) + 1)
            return ("relocate", task, old_vm, old_pos, new_vm, insert_at)
        return None

    if disable_two_opt or rng.random() < 0.36:
        for _ in range(16):
            first = rng.randrange(problem.n)
            second = rng.randrange(problem.n)
            vm_a, vm_b = state.assign[first], state.assign[second]
            if vm_a == vm_b:
                continue
            if problem.eligible(first, vm_b) and problem.eligible(second, vm_a):
                pos_a = state.queues[vm_a].index(first)
                pos_b = state.queues[vm_b].index(second)
                return ("swap", first, pos_a, vm_a, second, pos_b, vm_b)
        if disable_two_opt:
            return None

    queues = state.queues
    active = [vm for vm, queue in enumerate(queues) if len(queue) >= 2]
    if not active:
        return None
    late_vms = [
        vm for vm in active
        if state.parts[0][vm][5] > 0 and state.parts[0][vm][6]
    ]
    choices = late_vms if directed and late_vms and rng.random() < 0.75 else active
    vm = rng.choice(choices)
    queue = queues[vm]
    move_kind = rng.random()
    if move_kind < 0.65:
        length = rng.randint(2, min(8, len(queue)))
        if late_vms and vm in late_vms and rng.random() < 0.6:
            late_tasks = state.parts[0][vm][6]
            late_pos = queue.index(rng.choice(late_tasks))
            left = max(0, min(len(queue) - length, late_pos - rng.randrange(length)))
        else:
            left = rng.randrange(len(queue) - length + 1)
        return ("reverse", vm, left, left + length)
    if move_kind < 0.85:
        pos = rng.randrange(len(queue) - 1)
        return ("adjacent", vm, pos)
    source = rng.randrange(len(queue))
    target = rng.randrange(len(queue))
    if source == target:
        return ("adjacent", vm, min(source, len(queue) - 2))
    return ("or_opt", vm, source, target)


def _apply_move(state, move):
    if move is None:
        return None
    kind = move[0]
    if kind == "relocate":
        _, task, old_vm, old_pos, new_vm, insert_at = move
        affected = (old_vm, new_vm)
        changed_tasks = {task: old_vm}
    elif kind == "swap":
        _, first, pos_a, vm_a, second, pos_b, vm_b = move
        affected = (vm_a, vm_b)
        changed_tasks = {first: vm_a, second: vm_b}
    else:
        affected = (move[1],)
        changed_tasks = {}

    old_queues = {vm: state.queues[vm].copy() for vm in affected}
    old_parts = [
        {vm: state.parts[index][vm] for vm in affected}
        for index in range(len(state.parts))
    ]
    old_objective = state.objective

    if kind == "relocate":
        state.queues[old_vm].pop(old_pos)
        state.queues[new_vm].insert(min(insert_at, len(state.queues[new_vm])), task)
        state.assign[task] = new_vm
    elif kind == "swap":
        state.queues[vm_a][pos_a] = second
        state.queues[vm_b][pos_b] = first
        state.assign[first], state.assign[second] = vm_b, vm_a
    elif kind == "reverse":
        _, vm, left, right = move
        state.queues[vm][left:right + 1] = reversed(state.queues[vm][left:right + 1])
    elif kind == "adjacent":
        _, vm, pos = move
        state.queues[vm][pos], state.queues[vm][pos + 1] = (
            state.queues[vm][pos + 1], state.queues[vm][pos]
        )
    elif kind == "mh_repair":
        _, vm, repaired_queue = move
        state.queues[vm] = repaired_queue.copy()
    else:
        _, vm, source, target = move
        task = state.queues[vm].pop(source)
        state.queues[vm].insert(target, task)

    state.recompute(affected)
    return affected, old_queues, changed_tasks, old_parts, old_objective


def _undo_move(state, undo):
    if undo is None:
        return
    _, old_queues, changed_tasks, old_parts, old_objective = undo
    for vm, queue in old_queues.items():
        state.queues[vm] = queue
    for task, vm in changed_tasks.items():
        state.assign[task] = vm
    for scenario_index, parts in enumerate(old_parts):
        for vm, part in parts.items():
            state.parts[scenario_index][vm] = part
    state._combine()
    state.objective = old_objective


def _scenario_lengths(problem, count, rng):
    lengths = [problem.est_length]
    for _ in range(count):
        lengths.append([
            length * rng.lognormvariate(-0.5 * 0.3 ** 2, 0.3)
            for length in problem.est_length
        ])
    return lengths


def solve(problem, evaluate, rng):
    cpu_start = time.process_time()
    wall_start = time.perf_counter()
    cpu_deadline = cpu_start + 0.88 * problem.cpu_limit_s
    wall_deadline = wall_start + 0.82 * problem.time_limit_s
    options = EXPERIMENT_OPTIONS
    scenario_count = max(0, int(options.get("noise_scenarios", 0)))
    extra_sla_weight = float(options.get("sla_extra_weight", 0.0))
    disable_two_opt = bool(options.get("disable_two_opt", False))
    use_mh = bool(options.get("use_moore_hodgson", False))
    sa_fraction = min(0.45, max(0.0, float(options.get("sa_fraction", 0.45))))
    evaluator_ils = bool(options.get("evaluator_ils", False))
    risk_sigma = max(0.0, float(options.get("risk_sigma", 0.0)))
    risk_kappa = float(options.get("risk_kappa", 1.0))
    lengths = _scenario_lengths(problem, scenario_count, rng)
    urgent = _urgent_tasks(problem)
    eligible_vms = [problem.eligible_vms(task) for task in range(problem.n)]
    evaluated = set()
    best_actual_state = None
    best_actual_fitness = math.inf
    evaluate_calls = 0
    evaluate_wall_s = 0.0
    evaluate_cpu_s = 0.0
    improving_evaluations = 0
    rho_selected = 1.0
    planned_rhos = (1.0, 1.15, 1.3, 1.5)

    def time_left():
        return time.process_time() < cpu_deadline and time.perf_counter() < wall_deadline

    def record_evaluator_best():
        nonlocal best_actual_state, best_actual_fitness
        evaluator_best = getattr(evaluate, "best", None)
        evaluator_best_fitness = getattr(evaluate, "best_fitness", math.inf)
        if evaluator_best is not None and evaluator_best_fitness < best_actual_fitness:
            best_actual_fitness = evaluator_best_fitness
            best_actual_state = ScheduleState(
                problem, evaluator_best[0], evaluator_best[1], lengths,
                extra_sla_weight, risk_sigma, risk_kappa,
            )

    def submit_detailed(states):
        nonlocal best_actual_state, best_actual_fitness, evaluate_calls
        nonlocal evaluate_wall_s, evaluate_cpu_s, improving_evaluations
        fresh = []
        fresh_keys = set()
        schedules = []
        for state in states:
            key = state.key()
            if key in evaluated or key in fresh_keys:
                continue
            schedule = state.schedule()
            fresh.append((state, schedule))
            schedules.append(schedule)
            fresh_keys.add(key)
            if len(fresh) >= min(256, evaluate.remaining):
                break
        if not fresh or evaluate.remaining <= 0 or not time_left():
            return []
        evaluate_calls += 1
        call_wall_start = time.perf_counter()
        call_cpu_start = time.process_time()
        try:
            results = evaluate(schedules)
        except BudgetExhausted:
            evaluate_wall_s += time.perf_counter() - call_wall_start
            evaluate_cpu_s += time.process_time() - call_cpu_start
            evaluated.update(fresh_keys)
            record_evaluator_best()
            return []
        evaluate_wall_s += time.perf_counter() - call_wall_start
        evaluate_cpu_s += time.process_time() - call_cpu_start
        evaluated_results = []
        for (state, _), result in zip(fresh, results):
            evaluated.add(state.key())
            evaluated_results.append((state, result))
            if result.feasible and result.fitness is not None \
                    and result.fitness < best_actual_fitness:
                improving_evaluations += 1
                best_actual_fitness = result.fitness
                best_actual_state = state.clone()
        record_evaluator_best()
        return evaluated_results

    def submit(states):
        return len(submit_detailed(states))

    def materialize(base, move):
        candidate = base.clone()
        if _apply_move(candidate, move) is None:
            return None
        return candidate

    def random_neighbor(state):
        if use_mh and rng.random() < 0.15:
            move = _random_move_for_operator(
                problem, state, rng, urgent, eligible_vms,
                "mh_repair", rho_selected,
            )
            if move is not None:
                return move
        return _random_move(
            problem, state, rng, urgent, eligible_vms,
            disable_two_opt=disable_two_opt,
        )

    def make_state(schedule):
        return ScheduleState(
            problem, schedule[0], schedule[1], lengths, extra_sla_weight,
            risk_sigma, risk_kappa,
        )

    edd = make_state(_edd_mct(problem))
    if evaluate.remaining > 0:
        submit([edd])

    # A small EDD neighborhood and varied dispatching seeds give early actual
    # feedback before the more expensive search phases begin.
    initial_moves = []
    for _ in range(72):
        if not time_left():
            break
        move = _random_move(
            problem, edd, rng, urgent, eligible_vms,
            disable_two_opt=disable_two_opt,
        )
        undo = _apply_move(edd, move)
        if undo is not None:
            initial_moves.append((edd.objective, move))
            _undo_move(edd, undo)
    initial_moves.sort(key=lambda row: row[0])
    initial_neighbors = [
        state for _, move in initial_moves[:4]
        if (state := materialize(edd, move)) is not None
    ]
    submit(initial_neighbors)

    seeds = [
        make_state(_min_min(problem)),
        make_state(_greedy_variant(problem, "long")),
        make_state(_greedy_variant(problem, "slack")),
        make_state(_greedy_variant(problem, "cost")),
    ]
    seeds.sort(key=lambda state: state.objective)
    submit(seeds[:3])

    rho_variants = []
    if use_mh:
        base_seed = min([edd] + seeds, key=lambda state: state.objective)
        rho_variants = [
            (rho, _mh_reordered_state(base_seed, rho)) for rho in planned_rhos
        ]
        rho_results = submit_detailed([state for _, state in rho_variants])
        rho_by_key = {state.key(): rho for rho, state in rho_variants}
        actual_by_rho = {}
        for state, result in rho_results:
            if result.feasible and result.fitness is not None:
                actual_by_rho[rho_by_key[state.key()]] = result.fitness
        if actual_by_rho:
            rho_selected = min(actual_by_rho, key=actual_by_rho.get)
        edd = _mh_reordered_state(edd, rho_selected)
        seeds = [_mh_reordered_state(seed, rho_selected) for seed in seeds]
        # Use the chosen rho's reordered seeds as diverse starting points.
        submit(seeds[:3])

    seed_pool = [edd] + seeds + initial_neighbors
    best_surrogate = min(seed_pool, key=lambda state: state.objective).clone()
    current = best_surrogate.clone()

    # Calibrate temperature from the schedule's own uphill-move scale rather
    # than an arbitrary fraction of total fitness.
    sampled_uphill = []
    for _ in range(300):
        if not time_left():
            break
        move = _random_move(
            problem, current, rng, urgent, eligible_vms,
            disable_two_opt=disable_two_opt,
        )
        undo = _apply_move(current, move)
        if undo is not None:
            delta = current.objective - best_surrogate.objective
            if delta > 0:
                sampled_uphill.append(delta)
            _undo_move(current, undo)
    sampled_uphill.sort()
    temperature_start = sampled_uphill[len(sampled_uphill) // 2] / 1.2 \
        if sampled_uphill else max(1e-5, abs(current.objective) * 0.002)
    temperature_end = max(1e-8, 0.02 * temperature_start)
    sa_start = time.process_time()
    sa_deadline = sa_start + sa_fraction * max(0.0, cpu_deadline - sa_start)
    sa_span = max(sa_deadline - sa_start, 1e-9)
    temperature = temperature_start
    sa_iterations = 0
    sa_proposals = 0
    stagnant = 0
    restart_after = max(1000, 3 * problem.n)
    sa_snapshots = []
    snapshot_points = (0.25, 0.50, 0.75, 1.0)
    next_snapshot = 0

    while evaluate.remaining > 0 and time_left() and time.process_time() < sa_deadline:
        if sa_iterations % 20 == 0:
            progress = min(1.0, max(0.0, (time.process_time() - sa_start) / sa_span))
            temperature = temperature_start * (temperature_end / temperature_start) ** progress
            while next_snapshot < len(snapshot_points) \
                    and progress >= snapshot_points[next_snapshot]:
                sa_snapshots.append(current.clone())
                next_snapshot += 1
        move = random_neighbor(current)
        old_objective = current.objective
        undo = _apply_move(current, move)
        sa_iterations += 1
        if undo is None:
            continue
        sa_proposals += 1
        delta = current.objective - old_objective
        if delta <= 0.0 or rng.random() < math.exp(-min(delta / max(temperature, 1e-12), 700.0)):
            if current.objective < best_surrogate.objective:
                best_surrogate = current.clone()
                stagnant = 0
            else:
                stagnant += 1
        else:
            _undo_move(current, undo)
            stagnant += 1
        if stagnant >= restart_after and time_left():
            current = best_surrogate.clone()
            stagnant = 0

    sa_elapsed = time.process_time() - sa_start
    if evaluator_ils or (use_mh and sa_fraction <= 0.15):
        submit(sa_snapshots)
    else:
        submit([best_surrogate])

    # Spend the remaining budget exploring around the best actual schedule.
    batch_size = 8 if evaluate.budget <= 5000 else 16
    pool_size = 200 if evaluate.budget <= 5000 else 120
    local_iterations = 0
    operator_names = ["relocate", "swap", "reverse", "adjacent", "or_opt"]
    if use_mh:
        operator_names.append("mh_repair")
    operator_attempts = {name: 0 for name in operator_names}
    operator_wins = {name: 0 for name in operator_names}

    def operator_probabilities():
        rates = {
            name: operator_wins[name] / operator_attempts[name]
            if operator_attempts[name] else 0.0
            for name in operator_names
        }
        if not any(rates.values()):
            return {name: 1.0 / len(operator_names) for name in operator_names}
        floor = min(0.05, 1.0 / len(operator_names))
        excess = 1.0 - floor * len(operator_names)
        total_rate = sum(rates.values())
        return {
            name: floor + excess * rates[name] / total_rate
            for name in operator_names
        }

    def choose_operator(probabilities):
        draw = rng.random()
        cumulative = 0.0
        for name, probability in probabilities.items():
            cumulative += probability
            if draw < cumulative:
                return name
        return operator_names[-1]

    if evaluator_ils:
        current_state = best_actual_state.clone() if best_actual_state is not None else edd.clone()
        current_fitness = best_actual_fitness
        ils_start_fe = evaluate.used
        planned_fe = max(1, evaluate.remaining)
        temperature_start = None
        temperature_end = None
        temperature = 0.0
        batch_number = 0
        batches_without_best = 0
        kick_after = max(12, problem.n // 20)
        while evaluate.remaining > 0 and time_left():
            probabilities = operator_probabilities()
            pool = []
            for _ in range(pool_size):
                if not time_left():
                    break
                operator = choose_operator(probabilities)
                move = _random_move_for_operator(
                    problem, current_state, rng, urgent, eligible_vms,
                    operator, rho_selected if use_mh else None,
                )
                undo = _apply_move(current_state, move)
                if undo is None:
                    continue
                pool.append((current_state.objective, move, operator))
                _undo_move(current_state, undo)
            if not pool:
                break
            pool.sort(key=lambda row: row[0])
            chosen = pool[:min(2, len(pool))]
            exploration = pool[len(chosen):]
            random_count = min(max(0, batch_size - len(chosen)), len(exploration))
            if random_count:
                chosen.extend(rng.sample(exploration, random_count))
            candidates = []
            candidate_operators = {}
            for _, move, operator in chosen:
                state = materialize(current_state, move)
                if state is not None:
                    candidates.append(state)
                    candidate_operators[state.key()] = operator
            if not candidates:
                continue
            evaluated_batch = submit_detailed(candidates)
            local_iterations += len(pool)
            batch_number += 1
            if not evaluated_batch:
                if evaluate.remaining > 0 and not time_left():
                    break
                continue

            actual_neighbors = []
            positive_deltas = []
            for state, result in evaluated_batch:
                if not result.feasible or result.fitness is None:
                    continue
                operator = candidate_operators[state.key()]
                operator_attempts[operator] += 1
                if result.fitness < current_fitness:
                    operator_wins[operator] += 1
                delta = result.fitness - current_fitness
                if delta > 0.0:
                    positive_deltas.append(delta)
                actual_neighbors.append((result.fitness, state))
            if temperature_start is None:
                if positive_deltas:
                    temperature_start = statistics.median(positive_deltas) / 1.2
                else:
                    temperature_start = max(1e-5, abs(current_fitness) * 0.002)
                temperature_end = max(1e-8, temperature_start * 0.02)
                temperature = temperature_start

            improved_best_before = best_actual_fitness
            if actual_neighbors:
                next_fitness, next_state = min(actual_neighbors, key=lambda row: row[0])
                delta = next_fitness - current_fitness
                if delta <= 0.0 or rng.random() < math.exp(
                    -min(delta / max(temperature, 1e-12), 700.0)
                ):
                    current_state, current_fitness = next_state.clone(), next_fitness

            if best_actual_fitness < improved_best_before:
                batches_without_best = 0
            else:
                batches_without_best += 1
            progress = min(1.0, max(
                0.0, (evaluate.used - ils_start_fe) / planned_fe
            ))
            temperature = temperature_start * (
                temperature_end / temperature_start
            ) ** progress

            if batches_without_best >= kick_after and evaluate.remaining > 0 and time_left():
                kick = best_actual_state.clone()
                used_vms = set()
                for _ in range(3):
                    for _ in range(20):
                        operator = choose_operator(operator_probabilities())
                        move = _random_move_for_operator(
                            problem, kick, rng, urgent, eligible_vms, operator,
                            rho_selected if use_mh else None,
                        )
                        if move is None:
                            continue
                        affected_vms = (
                            {move[2], move[4]} if move[0] == "relocate"
                            else {move[3], move[6]} if move[0] == "swap"
                            else {move[1]}
                        )
                        if affected_vms & used_vms:
                            continue
                        undo = _apply_move(kick, move)
                        if undo is not None:
                            used_vms.update(affected_vms)
                            break
                    else:
                        break
                if kick.key() not in evaluated:
                    kick_results = submit_detailed([kick])
                    for state, result in kick_results:
                        if result.feasible and result.fitness is not None:
                            current_state = state.clone()
                            current_fitness = result.fitness
                batches_without_best = 0
        local_iterations += batch_number
    else:
        while evaluate.remaining > 0 and time_left():
            base = best_actual_state if best_actual_state is not None else best_surrogate
            pool = []
            for _ in range(pool_size):
                if not time_left():
                    break
                move = random_neighbor(base)
                undo = _apply_move(base, move)
                if undo is None:
                    continue
                pool.append((base.objective, move))
                _undo_move(base, undo)
            if not pool:
                break
            pool.sort(key=lambda row: row[0])
            top_count = min(batch_size - batch_size // 4, len(pool))
            chosen = pool[:top_count]
            exploration = pool[top_count:]
            random_count = min(batch_size - len(chosen), len(exploration))
            if random_count:
                chosen.extend(rng.sample(exploration, random_count))
            candidates = [
                state for _, move in chosen
                if (state := materialize(base, move)) is not None
            ]
            if not candidates:
                continue
            used = submit(candidates)
            local_iterations += len(pool)
            if used == 0 and evaluate.remaining > 0 and not time_left():
                break

    record_evaluator_best()
    cpu_elapsed = time.process_time() - cpu_start
    wall_elapsed = time.perf_counter() - wall_start
    if best_actual_state is not None:
        print(
            f"[hybrid-sa-2opt] FE={evaluate.used}/{evaluate.budget}, "
            f"best_actual={best_actual_fitness:.8g}, SA_iterations={sa_iterations}, "
            f"SA_proposals={sa_proposals}, SA_iter_s={sa_proposals / max(sa_elapsed, 1e-9):.1f}, "
            f"local_samples={local_iterations}, eval_calls={evaluate_calls}, "
            f"eval_wall_s={evaluate_wall_s:.3f}, eval_cpu_s={evaluate_cpu_s:.3f}, "
            f"cpu_outside_eval_s={max(0.0, cpu_elapsed - evaluate_cpu_s):.3f}, "
            f"improving_FE={improving_evaluations}, "
            f"improving_FE_pct={100.0 * improving_evaluations / max(1, evaluate.used):.2f}, "
            f"rho={rho_selected:.2f}, "
            f"CPU={cpu_elapsed:.3f}s, wall={wall_elapsed:.3f}s, "
            f"scenarios={len(lengths)}, extra_sla={extra_sla_weight:g}",
            file=sys.stderr,
        )
        return best_actual_state.schedule()
    return edd.schedule()


if __name__ == "__main__":
    run(solve)
