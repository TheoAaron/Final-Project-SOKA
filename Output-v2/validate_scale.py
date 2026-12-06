"""Exercise R4 at 1,000 tasks / 64 VMs with a 16 ms/FE delay model."""
from __future__ import annotations

import json
import random
import re
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(KIT))

import numpy as np
import program
from soka.instance import Instance
from soka_sdk import BudgetExhausted, Problem, Result


class EstimatedEvaluator:
    def __init__(self, problem, budget):
        self.problem = problem
        self.budget = budget
        self.used = 0
        self.best_fitness = float("inf")
        self.best = None

    @property
    def remaining(self):
        return self.budget - self.used

    def __call__(self, schedules):
        results = []
        for assign, prio in schedules:
            if self.remaining <= 0:
                raise BudgetExhausted()
            time.sleep(0.016)
            fitness = self.problem.surrogate(assign, prio)
            self.used += 1
            feasible = np.isfinite(fitness)
            if feasible and fitness < self.best_fitness:
                self.best_fitness = fitness
                self.best = (list(assign), list(prio))
            results.append(Result(float(fitness) if feasible else None, bool(feasible)))
        return results


def main():
    rng = random.Random(2026)
    template = Instance.load(KIT / "instances" / "P-G-N.json")
    source_tasks = template.public_dict()["tasks"]
    tasks = [source_tasks[rng.randrange(len(source_tasks))] for _ in range(1000)]
    scale_instance = Instance(
        id="Synthetic-1000x64",
        family="GoCJ synthetic scale check",
        vms=[dict(template.vms[i % len(template.vms)], id=i) for i in range(64)],
        est_length=np.array([task["est_length_mi"] for task in tasks], dtype=float),
        ram_req=np.array([task["ram_req_mb"] for task in tasks], dtype=np.int64),
        deadline=np.array([task["deadline_s"] for task in tasks], dtype=float),
        weights=dict(template.weights),
        constraints=dict(template.constraints),
        limits={
            "budget_fe": 5000,
            "wall_time_limit_s": 6,
            "cpu_time_limit_s": 3,
            "max_batch": 256,
        },
        bounds={},
    )
    scale_instance.compute_bounds()
    problem = Problem({
        "instance": scale_instance.public_dict(),
        "budget": 5000,
        "time_limit_s": 6,
        "cpu_limit_s": 3,
        "seed": 2026,
    })
    evaluator = EstimatedEvaluator(problem, 5000)
    program.EXPERIMENT_OPTIONS = {
        "noise_scenarios": 0,
        "sla_extra_weight": 0.0,
        "disable_two_opt": False,
        "use_moore_hodgson": True,
        "sa_fraction": 0.12,
        "evaluator_ils": True,
        "risk_sigma": 0.0,
        "risk_kappa": 1.0,
    }
    cpu_start, wall_start = time.process_time(), time.perf_counter()
    solver_log = StringIO()
    with redirect_stderr(solver_log), redirect_stdout(solver_log):
        assign, prio = program.solve(problem, evaluator, random.Random(2026))
    cpu_s, wall_s = time.process_time() - cpu_start, time.perf_counter() - wall_start
    log = solver_log.getvalue()
    print(log, end="")
    stats = re.search(
        r"SA_iterations=([0-9]+), SA_proposals=([0-9]+), SA_iter_s=([0-9.]+)",
        log,
    )
    if stats is None or int(stats.group(2)) == 0:
        raise AssertionError("scale run did not perform a Simulated Annealing move")
    feasible = len(assign) == 1000 and len(prio) == 1000 and all(
        problem.eligible(task, vm) for task, vm in enumerate(assign)
    )
    report = {
        "tasks": problem.n,
        "vms": problem.m,
        "feasible": feasible,
        "fitness": problem.surrogate(assign, prio),
        "FE": evaluator.used,
        "SA_iterations": int(stats.group(1)),
        "SA_proposals": int(stats.group(2)),
        "SA_iter_s": float(stats.group(3)),
        "CPU_s": cpu_s,
        "CPU_limit_s": problem.cpu_limit_s,
        "CPU_fraction": cpu_s / problem.cpu_limit_s,
        "wall_s": wall_s,
        "wall_limit_s": problem.time_limit_s,
        "wall_fraction": wall_s / problem.time_limit_s,
        "emulated_fe_delay_ms": 16,
    }
    if not feasible or report["CPU_fraction"] >= 0.90 or report["wall_fraction"] >= 0.85:
        raise AssertionError("scale run failed feasibility or runtime guard target")
    path = ROOT / "Output-v2" / "scale_1000x64.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
