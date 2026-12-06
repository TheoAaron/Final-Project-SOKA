"""Hybrid simulated annealing + 2-opt solver for the SOKA task scheduler."""
from __future__ import annotations

import math
import heapq
import bisect
import random
import statistics
import sys
import time

import numpy as np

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
    "use_clh": False,
    "online_refit": False,
}
LAST_CALIBRATION = {}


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


def _urgent_tasks(problem, lengths=None):
    """Precompute SLA-sensitive choices once; proposal generation must be cheap."""
    if problem.deadline is None:
        return list(range(problem.n))
    task_lengths = lengths if lengths is not None else problem.est_length
    return sorted(
        range(problem.n),
        key=lambda i: problem.deadline[i] / max(task_lengths[i], 1.0),
    )[:max(1, problem.n // 8)]


def _moore_hodgson_order(problem, tasks_on_vm, vm, rho, lengths=None):
    """EDD order with the longest estimated task deferred when a due date is missed."""
    if not tasks_on_vm:
        return []
    if problem.deadline is None:
        return list(tasks_on_vm)
    task_lengths = lengths if lengths is not None else problem.est_length
    effective_speed = problem.mips[vm] * problem.pes[vm]
    ordered = sorted(tasks_on_vm, key=lambda task: (problem.deadline[task], task))
    kept = []
    longest_heap = []
    total = 0.0
    deferred = []
    for task in ordered:
        duration = rho * task_lengths[task] / effective_speed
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
            candidate.problem, queue, vm, rho, candidate.lengths[0]
        )
    candidate.recompute(range(candidate.problem.m))
    return candidate


def _random_move_for_operator(
    problem, state, rng, urgent, eligible_vms, operator, rho=None,
):
    if operator == "lns":
        return _lns_move(problem, state, rng, eligible_vms, rho)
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


def _lns_move(problem, state, rng, eligible_vms, rho=None):
    active_vms = [
        vm for vm, queue in enumerate(state.queues) if len(queue) >= 2
    ]
    if not active_vms:
        return None
    vm_loads = sorted(
        active_vms, key=lambda vm: state.parts[0][vm][1], reverse=True
    )
    selected_vms = vm_loads[:min(2, len(vm_loads))]
    destroy_pool = []
    for vm in selected_vms:
        late = list(state.parts[0][vm][6])
        destroy_pool.extend(
            late + [task for task in state.queues[vm] if task not in late]
        )
    destroy_pool = list(dict.fromkeys(destroy_pool))
    destroy_count = min(
        len(destroy_pool), max(3, min(8, int(0.03 * problem.n)))
    )
    if destroy_count < 2:
        return None
    destroyed = rng.sample(destroy_pool, destroy_count)
    candidate = state.clone()
    affected = set()
    for task in destroyed:
        vm = candidate.assign[task]
        candidate.queues[vm].remove(task)
        affected.add(vm)
    candidate.recompute(affected)
    pending = set(destroyed)
    deadline = problem.deadline
    while pending:
        selected = None
        selected_regret = -math.inf
        for task in pending:
            choices = []
            for vm in eligible_vms[task]:
                queue = candidate.queues[vm]
                if deadline is None:
                    position = len(queue)
                else:
                    position = bisect.bisect_right(
                        [deadline[queued] for queued in queue],
                        deadline[task],
                    )
                old_queue = queue.copy()
                queue.insert(position, task)
                objective = 0.0
                for scenario_index, lengths in enumerate(candidate.lengths):
                    updated_parts = candidate.parts[scenario_index].copy()
                    updated_parts[vm] = candidate._vm_parts(
                        vm, queue, lengths
                    )
                    fitness, sla = candidate._combine_scenario(updated_parts)
                    objective += fitness + candidate.extra_sla_weight * sla
                objective /= len(candidate.lengths)
                choices.append((objective, vm, position))
                candidate.queues[vm] = old_queue
            if not choices:
                continue
            choices.sort(key=lambda choice: choice[0])
            best = choices[0]
            regret = choices[1][0] - best[0] if len(choices) > 1 else math.inf
            if regret > selected_regret:
                selected = (task, best[1], best[2])
                selected_regret = regret
        if selected is None:
            return None
        task, vm, position = selected
        candidate.queues[vm].insert(position, task)
        candidate.assign[task] = vm
        affected.add(vm)
        pending.remove(task)
        candidate.recompute((vm,))
    if rho is not None and deadline is not None:
        for vm in affected:
            candidate.queues[vm] = _moore_hodgson_order(
                problem, candidate.queues[vm], vm, rho, candidate.lengths[0]
            )
        candidate.recompute(affected)
    return (
        "lns",
        {vm: candidate.queues[vm].copy() for vm in affected},
        {task: candidate.assign[task] for task in destroyed},
    )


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
    elif kind == "lns":
        _, queue_updates, assignment_updates = move
        affected = tuple(queue_updates)
        changed_tasks = {
            task: state.assign[task] for task in assignment_updates
        }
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
    elif kind == "lns":
        _, queue_updates, assignment_updates = move
        for vm, queue in queue_updates.items():
            state.queues[vm] = queue.copy()
        for task, vm in assignment_updates.items():
            state.assign[task] = vm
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


def _batch_model(
    problem, assignments, priorities, lengths, with_jacobian=False,
    jacobian_indices=None,
):
    """Vectorized fitness and analytic length Jacobian for a batch of schedules."""
    assignments = np.asarray(assignments, dtype=np.int64)
    priorities = np.asarray(priorities, dtype=float)
    lengths = np.asarray(lengths, dtype=float)
    sample_count, task_count = assignments.shape
    if task_count != problem.n or priorities.shape != assignments.shape \
            or lengths.shape != (problem.n,):
        raise ValueError("calibration model received inconsistent array shapes")
    if np.any(assignments < 0) or np.any(assignments >= problem.m):
        raise ValueError("calibration assignments contain an invalid VM")
    task_ram = np.asarray(problem.ram_req, dtype=np.int64)
    vm_ram = np.asarray(problem.ram, dtype=np.int64)
    if np.any(task_ram[None, :] > vm_ram[assignments]):
        raise ValueError("calibration assignments violate RAM eligibility")

    vm_pes = np.asarray(problem.pes, dtype=np.int64)
    vm_mips = np.asarray(problem.mips, dtype=float)
    vm_rates = np.asarray(problem.rate, dtype=float)
    core_count = int(vm_pes.max())
    core_valid = np.arange(core_count)[None, :] < vm_pes[:, None]
    rows = np.arange(sample_count)
    task_ids = np.broadcast_to(np.arange(problem.n), assignments.shape)
    order = np.lexsort((task_ids, priorities, assignments), axis=1)
    durations = lengths[None, :] / vm_mips[assignments]
    vm_offsets = rows[:, None] * problem.m + assignments
    busy = np.bincount(
        vm_offsets.ravel(), weights=durations.ravel(),
        minlength=sample_count * problem.m,
    ).reshape(sample_count, problem.m) / vm_pes[None, :]
    ordered_vms = assignments[rows[:, None], order]
    ordered_durations = durations[rows[:, None], order]
    cumulative = np.cumsum(ordered_durations, axis=1)
    starts = np.empty_like(ordered_vms, dtype=bool)
    starts[:, 0] = True
    starts[:, 1:] = ordered_vms[:, 1:] != ordered_vms[:, :-1]
    positions = np.broadcast_to(np.arange(problem.n), order.shape)
    segment_starts = np.maximum.accumulate(
        np.where(starts, positions, 0), axis=1
    )
    rank_in_vm = positions - segment_starts
    segment_offset = cumulative[rows[:, None], segment_starts] \
        - ordered_durations[rows[:, None], segment_starts]
    finish = np.empty((sample_count, problem.n), dtype=float)
    finish[rows[:, None], order] = cumulative - segment_offset
    task_cores = np.zeros((sample_count, problem.n), dtype=np.int64)
    end_free = np.zeros((sample_count, problem.m, core_count), dtype=float)
    single_vms = np.flatnonzero(vm_pes == 1)
    end_free[:, single_vms, 0] = busy[:, single_vms]
    max_queue = int(rank_in_vm.max()) + 1
    vm_tasks = np.full(
        (sample_count, problem.m, max_queue), -1, dtype=np.int32
    )
    vm_tasks[rows[:, None], ordered_vms, rank_in_vm] = order
    vm_free = np.zeros((sample_count, problem.m, core_count), dtype=float)
    for rank in range(max_queue):
        tasks = vm_tasks[:, :, rank]
        active = (tasks >= 0) & (vm_pes[None, :] > 1)
        active_rows, active_vms = np.nonzero(active)
        if active_rows.size == 0:
            continue
        active_tasks = tasks[active_rows, active_vms]
        available = vm_free[active_rows, active_vms]
        valid = core_valid[active_vms]
        cores = np.argmin(np.where(valid, available, np.inf), axis=1)
        vm_free[active_rows, active_vms, cores] += (
            lengths[active_tasks] / vm_mips[active_vms]
        )
        finish[active_rows, active_tasks] = vm_free[
            active_rows, active_vms, cores
        ]
        task_cores[active_rows, active_tasks] = cores
    end_free[:, vm_pes > 1, :] = vm_free[:, vm_pes > 1, :]
    mean_load = busy.mean(axis=1)
    max_load = busy.max(axis=1)
    min_load = busy.min(axis=1)
    imbalance = np.divide(
        max_load - min_load, mean_load,
        out=np.zeros_like(mean_load), where=mean_load > 0.0,
    )
    makespan = finish.max(axis=1)
    cost = (durations * vm_rates[assignments]).sum(axis=1)
    finish_sum = finish.sum(axis=1)
    sla = np.zeros(sample_count, dtype=float)
    lateness = None
    if problem.deadline is not None:
        deadlines = np.asarray(problem.deadline, dtype=float)
        lateness = finish - deadlines[None, :]
        tardiness = np.maximum(0.0, lateness).sum(axis=1)
        late_count = (lateness > 0.05).sum(axis=1)
        sla = tardiness / problem.n / problem.bounds["makespan_norm"] \
            + late_count / problem.n

    weights = problem.weights
    makespan_norm = problem.bounds["makespan_norm"]
    cost_norm = problem.bounds["cost_norm"]
    fitness = (
        weights["makespan"] * makespan / makespan_norm
        + weights["cost"] * cost / cost_norm
        + weights["imbalance"] * imbalance
    )
    if weights.get("response", 0.0):
        fitness += weights["response"] * finish_sum / problem.n / makespan_norm
    if problem.deadline is not None and weights.get("sla", 0.0):
        fitness += weights["sla"] * sla

    deadline_cap = problem.constraints.get("deadline_s")
    cost_cap = problem.constraints.get("cost_max")
    penalty = np.zeros(sample_count, dtype=float)
    if deadline_cap:
        penalty += np.maximum(0.0, makespan - deadline_cap) / deadline_cap
    if cost_cap:
        penalty += np.maximum(0.0, cost - cost_cap) / cost_cap
    fitness += weights.get("lambda", 3.0) * penalty
    if not with_jacobian:
        return fitness

    flat_free = np.where(
        core_valid[None, :, :], end_free, -np.inf
    ).reshape(sample_count, -1)
    critical = np.argmax(flat_free, axis=1)
    critical_vms = critical // core_count
    critical_cores = critical % core_count
    critical_task = (
        (assignments == critical_vms[:, None])
        & (task_cores == critical_cores[:, None])
    )

    selected_pes = vm_pes[assignments]
    selected_mips = vm_mips[assignments]
    selected_rates = vm_rates[assignments]
    jacobian = (
        weights["cost"] * selected_rates / selected_mips / cost_norm
        + weights["makespan"] * critical_task / selected_mips / makespan_norm
        + weights["imbalance"] * (
            (
                (assignments == busy.argmax(axis=1)[:, None]).astype(float)
                - (assignments == busy.argmin(axis=1)[:, None]).astype(float)
            ) / (selected_mips * selected_pes * np.maximum(mean_load[:, None], 1e-30))
            - imbalance[:, None] / (
                np.maximum(mean_load[:, None], 1e-30) * problem.m
                * selected_mips * selected_pes
            )
        )
    )
    if problem.deadline is not None and weights.get("sla", 0.0):
        group_count = problem.m * core_count
        max_queue = int(rank_in_vm.max()) + 1
        ordered_cores = task_cores[rows[:, None], order]
        task_groups = ordered_vms * core_count + ordered_cores
        group_positions = (
            rows[:, None] * group_count + task_groups
        ) * max_queue + rank_in_vm
        group_size = sample_count * group_count * max_queue
        tardy_by_rank = (lateness > 0.0)[rows[:, None], order].ravel()
        late_suffix = np.bincount(
            group_positions.ravel(),
            weights=tardy_by_rank.astype(float),
            minlength=group_size,
        ).reshape(sample_count, group_count, max_queue)
        late_suffix = np.cumsum(late_suffix[..., ::-1], axis=2)[..., ::-1]
        ordered_late_downstream = late_suffix[
            rows[:, None], task_groups, rank_in_vm
        ]
        late_downstream = np.empty((sample_count, problem.n), dtype=float)
        late_downstream[rows[:, None], order] = ordered_late_downstream
        jacobian += (
            weights["sla"] * late_downstream
            / (selected_mips * problem.n * makespan_norm)
        )
    if weights.get("response", 0.0):
        group_count = problem.m * core_count
        max_queue = int(rank_in_vm.max()) + 1
        ordered_cores = task_cores[rows[:, None], order]
        task_groups = ordered_vms * core_count + ordered_cores
        group_positions = (
            rows[:, None] * group_count + task_groups
        ) * max_queue + rank_in_vm
        group_size = sample_count * group_count * max_queue
        downstream = np.bincount(
            group_positions.ravel(), minlength=group_size
        ).reshape(sample_count, group_count, max_queue)
        downstream = np.cumsum(downstream[..., ::-1], axis=2)[..., ::-1]
        ordered_downstream = downstream[
            rows[:, None], task_groups, rank_in_vm
        ]
        downstream_count = np.empty((sample_count, problem.n), dtype=float)
        downstream_count[rows[:, None], order] = ordered_downstream
        jacobian += (
            weights["response"] * downstream_count
            / (selected_mips * problem.n * makespan_norm)
        )
    if deadline_cap and np.any(makespan > deadline_cap):
        jacobian += (
            weights.get("lambda", 3.0)
            * (makespan > deadline_cap)[:, None] * critical_task / deadline_cap
            / selected_mips
        )
    if cost_cap:
        jacobian += (
            weights.get("lambda", 3.0) * (cost > cost_cap)[:, None]
            * selected_rates / selected_mips / cost_cap
        )
    jacobian *= np.asarray(problem.est_length)[None, :]
    if jacobian_indices is not None:
        jacobian = jacobian[:, np.asarray(jacobian_indices, dtype=np.int64)]
    return fitness, jacobian


def _fit_task_errors(
    problem, records, initial_errors=None, sigma_n=1e-3, prior_sigma=0.35,
    max_iter=12, loss="linear", cpu_deadline=None, active_indices=None,
):
    """Fit relative task-length errors with damped Gauss-Newton/LM."""
    assignments = np.asarray([record[0] for record in records], dtype=np.int64)
    priorities = np.asarray([record[1] for record in records], dtype=float)
    actual = np.asarray([record[2] for record in records], dtype=float)
    if active_indices is None:
        active_indices = np.arange(problem.n, dtype=np.int64)
        errors = np.zeros(problem.n, dtype=float) if initial_errors is None \
            else np.asarray(initial_errors, dtype=float).copy()
    else:
        active_indices = np.asarray(active_indices, dtype=np.int64)
        if initial_errors is None:
            errors = np.zeros(len(active_indices), dtype=float)
        else:
            initial_errors = np.asarray(initial_errors, dtype=float)
            errors = (
                initial_errors[active_indices].copy()
                if len(initial_errors) == problem.n
                else initial_errors.copy()
            )
    errors = np.clip(errors, -0.7, 2.5)
    damping = 1.0
    iterations = 0

    def objective(residual, candidate_errors):
        scaled = residual / sigma_n
        if loss == "huber":
            absolute = np.abs(scaled)
            data_loss = np.where(
                absolute <= 1.5, 0.5 * scaled ** 2,
                1.5 * (absolute - 0.75),
            ).sum()
        else:
            data_loss = 0.5 * np.dot(scaled, scaled)
        return float(data_loss + 0.5 * np.dot(candidate_errors, candidate_errors)
                     / (prior_sigma ** 2))

    for _ in range(max_iter):
        if cpu_deadline is not None and time.process_time() >= cpu_deadline:
            break
        full_errors = np.zeros(problem.n, dtype=float)
        full_errors[active_indices] = errors
        lengths = np.asarray(problem.est_length) * (1.0 + full_errors)
        predicted, jacobian = _batch_model(
            problem, assignments, priorities, lengths, with_jacobian=True,
            jacobian_indices=active_indices,
        )
        residual = actual - predicted
        scaled = residual / sigma_n
        if loss == "huber":
            weights = np.minimum(
                1.0, 1.5 / np.maximum(np.abs(scaled), 1e-30)
            )
        else:
            weights = np.ones_like(scaled)
        weighted_jacobian = jacobian * (np.sqrt(weights) / sigma_n)[:, None]
        weighted_residual = scaled * np.sqrt(weights)
        diagonal = np.einsum(
            "ij,ij->j", weighted_jacobian, weighted_jacobian
        )
        prior_precision = 1.0 / (prior_sigma ** 2)
        rhs = weighted_jacobian.T @ weighted_residual \
            - errors * prior_precision
        diagonal_damping = np.maximum(diagonal, 1e-8)
        regularizer = prior_precision + damping * diagonal_damping

        def normal_product(vector):
            return weighted_jacobian.T @ (
                weighted_jacobian @ vector
            ) + regularizer * vector

        step = np.zeros_like(errors)
        residual_cg = rhs.copy()
        preconditioned = residual_cg / np.maximum(
            diagonal + regularizer, 1e-12
        )
        direction = preconditioned.copy()
        residual_preconditioned = float(np.dot(
            residual_cg, preconditioned
        ))
        target_norm = 1e-6 * max(1.0, float(np.linalg.norm(rhs)))
        for _ in range(min(80, max(12, 2 * len(errors)))):
            if cpu_deadline is not None \
                    and time.process_time() >= cpu_deadline:
                break
            product = normal_product(direction)
            denominator = float(np.dot(direction, product))
            if denominator <= 1e-30:
                break
            alpha = residual_preconditioned / denominator
            step += alpha * direction
            residual_cg -= alpha * product
            if np.linalg.norm(residual_cg) <= target_norm:
                break
            next_preconditioned = residual_cg / np.maximum(
                diagonal + regularizer, 1e-12
            )
            next_residual_preconditioned = float(np.dot(
                residual_cg, next_preconditioned
            ))
            direction = next_preconditioned + (
                next_residual_preconditioned
                / max(residual_preconditioned, 1e-30)
            ) * direction
            residual_preconditioned = next_residual_preconditioned
        old_loss = objective(residual, errors)
        accepted = False
        relative_improvement = 0.0
        for _ in range(8):
            candidate = np.clip(errors + step, -0.7, 2.5)
            candidate_full_errors = np.zeros(problem.n, dtype=float)
            candidate_full_errors[active_indices] = candidate
            candidate_lengths = np.asarray(problem.est_length) * (
                1.0 + candidate_full_errors
            )
            candidate_fitness = _batch_model(
                problem, assignments, priorities, candidate_lengths
            )
            new_loss = objective(actual - candidate_fitness, candidate)
            if new_loss < old_loss:
                errors = candidate
                relative_improvement = (
                    old_loss - new_loss
                ) / max(abs(old_loss), 1e-12)
                damping = max(1e-8, damping * 0.4)
                accepted = True
                iterations += 1
                break
            damping = min(1e8, damping * 5.0)
        if not accepted or np.linalg.norm(step) <= 1e-5 * (
            1.0 + np.linalg.norm(errors)
        ) or relative_improvement < 0.01:
            break
    full_errors = np.zeros(problem.n, dtype=float)
    full_errors[active_indices] = errors
    return full_errors, {"iterations": iterations, "damping": damping}


def _calibration_validation(
    problem, records, fitted_errors, cpu_deadline=None,
    beta_values=(0.0, 0.25, 0.5, 0.75, 1.0, 1.2, 1.5),
    active_indices=None,
):
    assignments = np.asarray([record[0] for record in records], dtype=np.int64)
    priorities = np.asarray([record[1] for record in records], dtype=float)
    actual = np.asarray([record[2] for record in records], dtype=float)
    estimates = np.asarray(problem.est_length, dtype=float)
    baseline = _batch_model(problem, assignments, priorities, estimates)
    baseline_rmse = float(np.sqrt(np.mean((actual - baseline) ** 2)))
    if active_indices is None:
        active_indices = np.arange(problem.n, dtype=np.int64)
    else:
        active_indices = np.asarray(active_indices, dtype=np.int64)
    center = float(np.mean(np.asarray(fitted_errors)[active_indices]))
    best_beta, best_rmse, best_errors = 0.0, baseline_rmse, np.zeros(problem.n)
    for beta in beta_values:
        if cpu_deadline is not None and time.process_time() >= cpu_deadline:
            break
        errors = np.zeros(problem.n, dtype=float)
        errors[active_indices] = np.clip(
            center + beta * (
                np.asarray(fitted_errors)[active_indices] - center
            ),
            -0.7,
            2.5,
        )
        lengths = estimates * (1.0 + errors)
        predicted = _batch_model(problem, assignments, priorities, lengths)
        rmse = float(np.sqrt(np.mean((actual - predicted) ** 2)))
        if rmse < best_rmse or (beta == 0.0 and rmse == baseline_rmse):
            best_beta, best_rmse, best_errors = beta, rmse, errors
    accepted = baseline_rmse > 0.0 and best_rmse < 0.7 * baseline_rmse
    if not accepted:
        best_errors = np.zeros(problem.n)
        best_beta = 0.0
        best_rmse = baseline_rmse
    return best_errors, {
        "accepted": accepted,
        "beta": float(best_beta),
        "validation_rmse_before": baseline_rmse,
        "validation_rmse_after": best_rmse,
        "validation_gate": 0.7,
    }


def _calibration_plan(problem):
    if problem.cpu_limit_s < 10.0 or problem.time_limit_s < 10.0:
        return None
    if problem.n >= 1000:
        latency_s = 0.015
    elif problem.n >= 800:
        latency_s = 0.013
    elif problem.n >= 600:
        latency_s = 0.009
    elif problem.n >= 500:
        latency_s = 0.0075
    else:
        latency_s = 0.0045
    probe_count = min(
        int(0.25 * problem.budget),
        int(0.20 * problem.time_limit_s / latency_s),
    )
    if probe_count < 24:
        return None
    active_count = min(problem.n, probe_count // 2)
    if active_count < 12:
        return None
    pfrac = 0.3 if problem.family.casefold() == "sdsc" else 0.6
    return probe_count, active_count, pfrac, 16


def _calibration_probes(
    problem, count, rng, eligible_vms, active_indices=None, pfrac=0.6,
):
    base_assign, _ = _greedy_variant(problem, "long")
    priorities = list(problem.deadline) if problem.deadline is not None \
        else list(range(problem.n))
    schedules = []
    seen = set()
    attempts = 0
    active_tasks = set(active_indices) if active_indices is not None else None
    while len(schedules) < count and attempts < max(100, count * 20):
        attempts += 1
        assignment = list(base_assign)
        changed = False
        for task, old_vm in enumerate(base_assign):
            probability = pfrac if active_tasks is None \
                or task in active_tasks else 0.1
            if rng.random() >= probability:
                continue
            targets = [vm for vm in eligible_vms[task] if vm != old_vm]
            if targets:
                assignment[task] = rng.choice(targets)
                changed = True
        key = tuple(assignment)
        if changed and key not in seen:
            seen.add(key)
            schedules.append((assignment, priorities.copy()))
    return schedules


def solve(problem, evaluate, rng):
    global LAST_CALIBRATION
    LAST_CALIBRATION = {}
    cpu_start = time.process_time()
    wall_start = time.perf_counter()
    cpu_deadline = cpu_start + max(
        0.0, 0.88 * problem.cpu_limit_s - 0.15
    )
    wall_deadline = wall_start + max(
        0.0, 0.82 * problem.time_limit_s - 0.50
    )
    options = EXPERIMENT_OPTIONS
    scenario_count = max(0, int(options.get("noise_scenarios", 0)))
    extra_sla_weight = float(options.get("sla_extra_weight", 0.0))
    disable_two_opt = bool(options.get("disable_two_opt", False))
    use_mh = bool(options.get("use_moore_hodgson", False))
    use_lns = bool(options.get("use_lns", False))
    sa_fraction = min(0.45, max(0.0, float(options.get("sa_fraction", 0.45))))
    evaluator_ils = bool(options.get("evaluator_ils", False))
    risk_sigma = max(0.0, float(options.get("risk_sigma", 0.0)))
    risk_kappa = float(options.get("risk_kappa", 1.0))
    use_clh = bool(options.get("use_clh", False))
    online_refit = bool(options.get("online_refit", False))
    lengths = _scenario_lengths(problem, scenario_count, rng)
    urgent = _urgent_tasks(problem)
    eligible_vms = [problem.eligible_vms(task) for task in range(problem.n)]
    evaluated = set()
    online_records = []
    capture_online_records = False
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
            if result.feasible and result.fitness is not None:
                schedule = state.schedule()
                if capture_online_records:
                    online_records.append((
                        schedule[0].copy(), schedule[1].copy(),
                        float(result.fitness),
                    ))
                    if len(online_records) > 512:
                        del online_records[:-512]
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

    lns_generation_attempts = 0
    lns_generation_limit = max(8, int(0.01 * problem.n))
    lns_sa_generation_limit = max(1, lns_generation_limit // 2)

    def operator_move(state, operator):
        nonlocal lns_generation_attempts
        if operator == "lns":
            if lns_generation_attempts >= lns_generation_limit:
                return None
            lns_generation_attempts += 1
        return _random_move_for_operator(
            problem, state, rng, urgent, eligible_vms, operator,
            rho_selected if use_mh else None,
        )

    def random_neighbor(state):
        if use_lns and lns_generation_attempts < lns_sa_generation_limit \
                and rng.random() < 0.001:
            move = operator_move(state, "lns")
            if move is not None:
                return move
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

    calibration_training = []
    calibration_validation = []
    calibration_errors = np.zeros(problem.n, dtype=float)
    initial_calibration_fit_cpu_s = 0.0
    initial_calibration_iterations = 0
    initial_training_count = 0
    calibration_info = {
        "enabled": use_clh,
        "attempted": False,
        "accepted": False,
        "reason": "disabled" if not use_clh else "not_started",
        "probe_target": 0,
        "parameterized_tasks": 0,
        "probe_FE": 0,
        "probe_cpu_s": 0.0,
        "fit_cpu_s": 0.0,
        "probe_wall_s": 0.0,
        "fit_wall_s": 0.0,
        "fit_iterations": 0,
        "beta": 0.0,
        "validation_rmse_before": 0.0,
        "validation_rmse_after": 0.0,
        "refits": 0,
        "refit_cpu_s": 0.0,
    }

    def install_calibrated_errors(errors):
        nonlocal lengths, urgent, edd, seeds, initial_neighbors
        nonlocal best_actual_state
        base_estimates = np.asarray(problem.est_length, dtype=float)
        fitted_lengths = base_estimates * (1.0 + np.asarray(errors, dtype=float))
        scale = fitted_lengths / base_estimates
        lengths = [fitted_lengths.tolist()] + [
            (np.asarray(scenario, dtype=float) * scale).tolist()
            for scenario in lengths[1:]
        ]
        urgent = _urgent_tasks(problem, lengths[0])
        edd = make_state(edd.schedule())
        seeds = [make_state(state.schedule()) for state in seeds]
        initial_neighbors = [
            make_state(state.schedule()) for state in initial_neighbors
        ]
        if use_mh:
            edd = _mh_reordered_state(edd, rho_selected)
            seeds = [_mh_reordered_state(state, rho_selected) for state in seeds]
        if best_actual_state is not None:
            best_actual_state = make_state(best_actual_state.schedule())

    if use_clh:
        calibration_info["attempted"] = True
        plan = _calibration_plan(problem)
        if plan is None:
            if problem.family.casefold() in {"gocj", "sdsc"}:
                calibration_info["reason"] = (
                    "insufficient_cpu_budget" if problem.cpu_limit_s < 10.0
                    else "insufficient_probe_budget"
                )
            else:
                calibration_info["reason"] = "unvalidated_family"
        else:
            target_count, active_count, pfrac, fit_iterations = plan
            active_indices = np.argsort(
                np.asarray(problem.est_length, dtype=float)
            )[-active_count:]
            calibration_info["probe_target"] = target_count
            calibration_info["parameterized_tasks"] = active_count
            probe_count = min(target_count, int(0.25 * evaluate.budget))
            if probe_count < 24 or active_count > probe_count // 2:
                calibration_info["reason"] = "insufficient_sparse_budget"
            elif probe_count > evaluate.remaining:
                calibration_info["reason"] = "insufficient_FE"
            elif not time_left():
                calibration_info["reason"] = "runtime_guard"
            else:
                probe_start_cpu = time.process_time()
                probe_start_wall = time.perf_counter()
                probe_rng = random.Random(problem.seed ^ 0xC1A8)
                probe_candidate_count = min(64, int(0.10 * probe_count))
                probe_candidate_pool = {}
                candidate_attempts = 0
                while len(probe_candidate_pool) < probe_candidate_count \
                        and candidate_attempts < max(
                            100, 12 * probe_candidate_count
                        ):
                    candidate_attempts += 1
                    move = _random_move(
                        problem, best_actual_state, probe_rng, urgent,
                        eligible_vms,
                    )
                    if move is None:
                        continue
                    candidate = materialize(best_actual_state, move)
                    if candidate is None or candidate.key() in evaluated:
                        continue
                    probe_candidate_pool[candidate.key()] = candidate
                probe_candidate_states = sorted(
                    probe_candidate_pool.values(),
                    key=lambda state: state.objective,
                )[:probe_candidate_count]
                probe_candidate_schedules = [
                    state.schedule() for state in probe_candidate_states
                ]
                probe_schedules = _calibration_probes(
                    problem,
                    probe_count - len(probe_candidate_schedules),
                    probe_rng,
                    eligible_vms,
                    active_indices=active_indices,
                    pfrac=pfrac,
                )
                probe_batch_size = 64
                probe_scores = []
                model_lengths = np.asarray(problem.est_length, dtype=float)
                for start in range(0, len(probe_schedules), probe_batch_size):
                    assignments = np.asarray([
                        schedule[0]
                        for schedule in probe_schedules[
                            start:start + probe_batch_size
                        ]
                    ], dtype=np.int64)
                    priorities = np.asarray([
                        schedule[1]
                        for schedule in probe_schedules[
                            start:start + probe_batch_size
                        ]
                    ], dtype=float)
                    probe_scores.extend(_batch_model(
                        problem, assignments, priorities, model_lengths
                    ).tolist())
                probe_order = sorted(
                    range(len(probe_schedules)),
                    key=lambda index: (probe_scores[index], index),
                )
                probe_schedules = [
                    probe_schedules[index] for index in probe_order
                ]
                probe_schedules = (
                    probe_candidate_schedules + probe_schedules
                )
                probe_records = []
                probe_states = []
                for start in range(0, len(probe_schedules), probe_batch_size):
                    if not time_left():
                        break
                    probe_states = [
                        make_state(schedule)
                        for schedule in probe_schedules[
                            start:start + probe_batch_size
                        ]
                    ]
                    for state, result in submit_detailed(probe_states):
                        if result.feasible and result.fitness is not None:
                            schedule = state.schedule()
                            probe_records.append((
                                schedule[0], schedule[1], float(result.fitness)
                            ))
                del probe_schedules, probe_states
                calibration_info["probe_FE"] = len(probe_records)
                calibration_info["probe_wall_s"] = (
                    time.perf_counter() - probe_start_wall
                )
                calibration_info["probe_cpu_s"] = (
                    time.process_time() - probe_start_cpu
                )
                if len(probe_records) < max(12, int(0.85 * probe_count)):
                    calibration_info["reason"] = "incomplete_probe_batch"
                elif not time_left():
                    calibration_info["reason"] = "runtime_guard"
                else:
                    probe_records.sort(
                        key=lambda record: (
                            tuple(record[0]), tuple(record[1])
                        )
                    )
                    permutation = np.random.default_rng(
                        problem.seed ^ 0xC1A8
                    ).permutation(len(probe_records))
                    validation_count = max(
                        3, int(math.ceil(0.15 * len(probe_records)))
                    )
                    validation_indices = set(
                        int(index) for index in permutation[:validation_count]
                    )
                    calibration_training = [
                        record for index, record in enumerate(probe_records)
                        if index not in validation_indices
                    ]
                    calibration_validation = [
                        probe_records[int(index)]
                        for index in permutation[:validation_count]
                    ]
                    fit_start_cpu = time.process_time()
                    fit_start_wall = time.perf_counter()
                    fit_cpu_deadline = min(
                        cpu_deadline,
                        fit_start_cpu + 0.25 * problem.cpu_limit_s,
                    )
                    fitted_errors, fit_info = _fit_task_errors(
                        problem, calibration_training,
                        sigma_n=1.5e-3, prior_sigma=0.35,
                        max_iter=fit_iterations,
                        cpu_deadline=fit_cpu_deadline,
                        active_indices=active_indices,
                    )
                    calibrated_errors, validation_info = _calibration_validation(
                        problem, calibration_validation, fitted_errors,
                        cpu_deadline=fit_cpu_deadline,
                    )
                    calibration_info.update(validation_info)
                    calibration_info["fit_iterations"] = fit_info["iterations"]
                    calibration_info["fit_cpu_s"] = (
                        time.process_time() - fit_start_cpu
                    )
                    calibration_info["fit_wall_s"] = (
                        time.perf_counter() - fit_start_wall
                    )
                    initial_calibration_fit_cpu_s = calibration_info[
                        "fit_cpu_s"
                    ]
                    initial_calibration_iterations = fit_info["iterations"]
                    initial_training_count = len(calibration_training)
                    if validation_info["accepted"] and time_left():
                        calibration_errors = calibrated_errors
                        calibration_info["reason"] = "accepted"
                        install_calibrated_errors(calibration_errors)
                        calibration_info["error_estimates"] = (
                            calibration_errors.tolist()
                        )
                        capture_online_records = online_refit
                    else:
                        calibration_info["reason"] = "validation_gate"

    LAST_CALIBRATION = calibration_info

    seed_pool = [edd] + seeds + initial_neighbors
    best_surrogate = min(seed_pool, key=lambda state: state.objective).clone()
    current = best_surrogate.clone()
    next_online_refit_fe = evaluate.used + 500

    def try_online_refit():
        nonlocal calibration_errors, calibration_training
        nonlocal best_actual_state, best_surrogate
        if not online_refit or not calibration_info["accepted"] \
                or not calibration_validation or not time_left():
            return False
        remaining_fit_cpu = max(
            0.0, 0.25 * problem.cpu_limit_s - calibration_info["fit_cpu_s"]
        )
        per_iteration_cpu = initial_calibration_fit_cpu_s / max(
            1, initial_calibration_iterations
        )
        data_scale = len(calibration_training) / max(1, initial_training_count)
        expected_refit_cpu = (
            1.5 * per_iteration_cpu * data_scale
            + 0.2 * initial_calibration_fit_cpu_s
        )
        if remaining_fit_cpu < max(0.1, expected_refit_cpu):
            return False
        new_records = online_records[-128:]
        if not new_records:
            return False
        online_records.clear()
        calibration_training.extend(new_records)
        fit_start_cpu = time.process_time()
        fit_start_wall = time.perf_counter()
        online_fit_deadline = min(
            cpu_deadline, fit_start_cpu + remaining_fit_cpu
            - 0.2 * initial_calibration_fit_cpu_s
        )
        online_validation_deadline = min(
            cpu_deadline, fit_start_cpu + remaining_fit_cpu
        )
        fitted_errors, fit_info = _fit_task_errors(
            problem, calibration_training,
            initial_errors=calibration_errors,
            sigma_n=1e-3, prior_sigma=0.35, max_iter=1,
            cpu_deadline=online_fit_deadline,
            active_indices=active_indices,
        )
        if fit_info["iterations"] == 0:
            return False
        if time.process_time() >= online_validation_deadline:
            used_cpu = time.process_time() - fit_start_cpu
            calibration_info["refit_cpu_s"] += used_cpu
            calibration_info["fit_cpu_s"] += used_cpu
            used_wall = time.perf_counter() - fit_start_wall
            calibration_info["fit_wall_s"] += used_wall
            return False
        calibrated_errors, validation_info = _calibration_validation(
            problem, calibration_validation, fitted_errors,
            cpu_deadline=online_validation_deadline,
            beta_values=(0.0, 0.5, 1.0),
            active_indices=active_indices,
        )
        used_cpu = time.process_time() - fit_start_cpu
        used_wall = time.perf_counter() - fit_start_wall
        calibration_info["refit_cpu_s"] += used_cpu
        calibration_info["fit_wall_s"] += used_wall
        calibration_info["refit_attempts"] = (
            calibration_info.get("refit_attempts", 0) + 1
        )
        calibration_info["fit_cpu_s"] += used_cpu
        if validation_info["accepted"] and validation_info[
            "validation_rmse_after"
        ] < calibration_info["validation_rmse_after"]:
            calibration_errors = calibrated_errors
            calibration_training = calibration_training.copy()
            calibration_info["validation_rmse_after"] = validation_info[
                "validation_rmse_after"
            ]
            calibration_info["beta"] = validation_info["beta"]
            calibration_info["fit_iterations"] += fit_info["iterations"]
            calibration_info["refits"] += 1
            calibration_info["error_estimates"] = calibration_errors.tolist()
            install_calibrated_errors(calibration_errors)
            best_surrogate = make_state(best_surrogate.schedule())
            return True
        return False

    def maybe_online_refit():
        nonlocal next_online_refit_fe
        if not online_refit or evaluate.used < next_online_refit_fe:
            return False
        while next_online_refit_fe <= evaluate.used:
            next_online_refit_fe += 500
        return try_online_refit()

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
    remaining_cpu = max(0.0, cpu_deadline - sa_start)
    sa_budget = sa_fraction * remaining_cpu
    if calibration_info["accepted"]:
        sa_budget = max(sa_budget, 0.35 * problem.cpu_limit_s)
    sa_budget = min(remaining_cpu, sa_budget)
    sa_deadline = sa_start + sa_budget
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
    if calibration_info["accepted"]:
        post_sa_pool = []
        for _ in range(64):
            if not time_left():
                break
            move = random_neighbor(best_surrogate)
            undo = _apply_move(best_surrogate, move)
            if undo is not None:
                post_sa_pool.append((best_surrogate.objective, move))
                _undo_move(best_surrogate, undo)
        post_sa_pool.sort(key=lambda row: row[0])
        post_sa_candidates = [best_surrogate] + sa_snapshots
        post_sa_candidates.extend(
            state for _, move in post_sa_pool[:12]
            if (state := materialize(best_surrogate, move)) is not None
        )
        submit_detailed(post_sa_candidates[:16])
    elif evaluator_ils or (use_mh and sa_fraction <= 0.15):
        submit(sa_snapshots)
    else:
        submit([best_surrogate])

    try_online_refit()
    next_online_refit_fe = evaluate.used + 500

    # Spend the remaining budget exploring around the best actual schedule.
    batch_size = 8 if evaluate.budget <= 5000 else 16
    pool_size = 200 if evaluate.budget <= 5000 else 120
    local_iterations = 0
    operator_names = (
        ["relocate", "swap", "adjacent", "or_opt"]
        if disable_two_opt
        else ["relocate", "swap", "reverse", "adjacent", "or_opt"]
    )
    if use_mh:
        operator_names.append("mh_repair")
    if use_lns:
        operator_names.append("lns")
    operator_attempts = {name: 0 for name in operator_names}
    operator_wins = {name: 0 for name in operator_names}

    def operator_probabilities():
        rates = {
            name: operator_wins[name] / operator_attempts[name]
            if operator_attempts[name] else 0.0
            for name in operator_names
        }
        if not any(rates.values()):
            if "lns" in operator_names:
                ordinary = [name for name in operator_names if name != "lns"]
                return {
                    **{name: 0.95 / len(ordinary) for name in ordinary},
                    "lns": 0.05,
                }
            return {name: 1.0 / len(operator_names) for name in operator_names}
        floor = min(0.05, 1.0 / len(operator_names))
        excess = 1.0 - floor * len(operator_names)
        total_rate = sum(rates.values())
        return {
            name: floor + excess * rates[name] / total_rate
            for name in operator_names
        }

    def choose_operator(probabilities):
        if "lns" in probabilities \
                and lns_generation_attempts >= lns_generation_limit:
            probabilities = {
                name: probability for name, probability in probabilities.items()
                if name != "lns"
            }
            total_probability = sum(probabilities.values())
            probabilities = {
                name: probability / total_probability
                for name, probability in probabilities.items()
            }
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
                move = operator_move(current_state, operator)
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
                        move = operator_move(kick, operator)
                        if move is None:
                            continue
                        affected_vms = (
                            {move[2], move[4]} if move[0] == "relocate"
                            else {move[3], move[6]} if move[0] == "swap"
                            else set(move[1]) if move[0] == "lns"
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
            if maybe_online_refit():
                current_state = best_actual_state.clone()
                current_fitness = best_actual_fitness
        local_iterations += batch_number
    else:
        while evaluate.remaining > 0 and time_left():
            base = best_actual_state if best_actual_state is not None else best_surrogate
            pool = []
            for _ in range(pool_size):
                if not time_left():
                    break
                operator = choose_operator(operator_probabilities()) \
                    if use_lns else None
                move = operator_move(base, operator) if use_lns \
                    else random_neighbor(base)
                undo = _apply_move(base, move)
                if undo is None:
                    continue
                pool.append((base.objective, move, operator))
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
            candidates = []
            candidate_operators = {}
            for _, move, operator in chosen:
                state = materialize(base, move)
                if state is not None:
                    candidates.append(state)
                    candidate_operators[state.key()] = operator
            if not candidates:
                continue
            reference_fitness = best_actual_fitness
            evaluated_batch = submit_detailed(candidates)
            for state, result in evaluated_batch:
                operator = candidate_operators[state.key()]
                if use_lns and result.feasible and result.fitness is not None:
                    operator_attempts[operator] += 1
                    if result.fitness < reference_fitness:
                        operator_wins[operator] += 1
            used = len(evaluated_batch)
            local_iterations += len(pool)
            maybe_online_refit()
            if used == 0 and evaluate.remaining > 0 and not time_left():
                break

    record_evaluator_best()
    cpu_elapsed = time.process_time() - cpu_start
    wall_elapsed = time.perf_counter() - wall_start
    if best_actual_state is not None:
        calibration_log = (
            f"calibration_enabled={int(calibration_info['enabled'])}, "
            f"calibration_attempted={int(calibration_info['attempted'])}, "
            f"calibration_accepted={int(calibration_info['accepted'])}, "
            f"calibration_reason={calibration_info['reason']}, "
            f"calibration_probe_FE={calibration_info['probe_FE']}, "
            f"calibration_probe_cpu_s={calibration_info['probe_cpu_s']:.3f}, "
            f"calibration_fit_cpu_s={calibration_info['fit_cpu_s']:.3f}, "
            f"calibration_probe_wall_s={calibration_info['probe_wall_s']:.3f}, "
            f"calibration_fit_wall_s={calibration_info['fit_wall_s']:.3f}, "
            f"calibration_fit_iterations={calibration_info['fit_iterations']}, "
            f"calibration_beta={calibration_info['beta']:.2f}, "
            f"calibration_refits={calibration_info['refits']}, "
            f"calibration_refit_cpu_s={calibration_info['refit_cpu_s']:.3f}, "
            f"lns_evaluated={operator_attempts.get('lns', 0)}, "
            f"lns_wins={operator_wins.get('lns', 0)}"
        )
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
            f"scenarios={len(lengths)}, extra_sla={extra_sla_weight:g}, "
            f"{calibration_log}",
            file=sys.stderr,
        )
        return best_actual_state.schedule()
    return edd.schedule()


if __name__ == "__main__":
    run(solve)
