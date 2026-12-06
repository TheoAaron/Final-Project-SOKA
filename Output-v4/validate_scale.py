"""Check safe CLH fallback and solver runtime at 1,000 tasks / 64 VMs."""
from __future__ import annotations

import json
import random
import re
import sys
import time
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(KIT))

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
        for assign, priority in schedules:
            if self.remaining <= 0:
                raise BudgetExhausted()
            time.sleep(0.016)
            fitness = self.problem.surrogate(assign, priority)
            self.used += 1
            feasible = np.isfinite(fitness)
            if feasible and fitness < self.best_fitness:
                self.best_fitness = fitness
                self.best = (list(assign), list(priority))
            results.append(Result(float(fitness) if feasible else None, bool(feasible)))
        return results


def main():
    rng = random.Random(2026)
    template = Instance.load(KIT / "instances" / "P-G-N.json")
    tasks = template.public_dict()["tasks"]
    tasks = [tasks[rng.randrange(len(tasks))] for _ in range(1000)]
    instance = Instance(
        id="Synthetic-1000x64",
        family="GoCJ",
        vms=[dict(template.vms[i % len(template.vms)], id=i) for i in range(64)],
        est_length=np.asarray(
            [task["est_length_mi"] for task in tasks], dtype=float
        ),
        ram_req=np.asarray(
            [task["ram_req_mb"] for task in tasks], dtype=np.int64
        ),
        deadline=np.asarray(
            [task["deadline_s"] for task in tasks], dtype=float
        ),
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
    instance.compute_bounds()
    problem = Problem({
        "instance": instance.public_dict(),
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
        "sa_fraction": 0.45,
        "evaluator_ils": False,
        "risk_sigma": 0.0,
        "risk_kappa": 1.0,
        "use_clh": True,
        "online_refit": True,
    }
    log = StringIO()
    cpu_start, wall_start = time.process_time(), time.perf_counter()
    with redirect_stderr(log):
        assign, priority = program.solve(
            problem, evaluator, random.Random(2026)
        )
    cpu_s = time.process_time() - cpu_start
    wall_s = time.perf_counter() - wall_start
    stats = re.search(
        r"SA_iterations=([0-9]+), SA_proposals=([0-9]+)", log.getvalue()
    )
    feasible = len(assign) == problem.n and all(
        problem.eligible(task, vm) for task, vm in enumerate(assign)
    )
    report = {
        "tasks": problem.n,
        "vms": problem.m,
        "feasible": feasible,
        "FE": evaluator.used,
        "SA_proposals": int(stats.group(2)) if stats else 0,
        "CPU_s": cpu_s,
        "CPU_limit_s": problem.cpu_limit_s,
        "wall_s": wall_s,
        "wall_limit_s": problem.time_limit_s,
        "calibration": program.LAST_CALIBRATION,
    }
    print(json.dumps(report, indent=2))
    if not feasible or not stats or int(stats.group(2)) == 0:
        raise AssertionError("scale run failed feasibility or skipped SA")
    if report["calibration"]["reason"] != "insufficient_cpu_budget" \
            or report["calibration"]["probe_FE"] != 0:
        raise AssertionError("scale run did not safely skip calibration")
    if cpu_s >= 0.88 * problem.cpu_limit_s \
            or wall_s >= 0.82 * problem.time_limit_s:
        raise AssertionError("scale run exceeded a solver time guard")
    output = ROOT / "Output-v4" / "scale_1000x64.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(log.getvalue(), end="")


if __name__ == "__main__":
    main()
