"""Run the local solver across public instances and report anchor-relative results.

This in-process runner avoids the local judge's Unix-only preexec_fn on Windows;
it uses the same public Problem API and actual Oracle as the judge.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(KIT))

from soka.instance import Instance
from soka.oracle import Oracle, round_sig
from soka.scoring import quality, violation_measure, compliance, stability, efficiency
from soka_sdk import BudgetExhausted, Problem, Result
import program


class LocalEvaluator:
    """Keep evaluator semantics, including one FE per submitted schedule."""

    def __init__(self, oracle: Oracle, budget: int):
        self.oracle = oracle
        self.budget = budget
        self.used = 0
        self.best_fitness = math.inf
        self.checkpoints = {}

    @property
    def remaining(self) -> int:
        return self.budget - self.used

    def __call__(self, solutions):
        results = []
        for assign, prio in solutions:
            if self.remaining <= 0:
                raise BudgetExhausted()
            raw = self.oracle.evaluate(assign, prio, count=False)
            self.used += 1
            if raw.feasible and raw.fitness < self.best_fitness:
                self.best_fitness = raw.fitness
            for fraction in (0.10, 0.25, 0.50):
                key = f"{int(100 * fraction)}%"
                if key not in self.checkpoints and self.used >= math.ceil(fraction * self.budget):
                    self.checkpoints[key] = self.best_fitness
            results.append(Result(
                round_sig(raw.fitness) if raw.feasible else None,
                raw.feasible,
                raw.reason,
            ))
        return results


def run_one(instance_path: Path, seed: int):
    instance = Instance.load(instance_path)
    public = json.loads(instance_path.read_text(encoding="utf-8"))
    budget = int(instance.limits["budget_fe"])
    init = {
        "instance": instance.public_dict(),
        "budget": budget,
        "time_limit_s": instance.limits["wall_time_limit_s"],
        "cpu_limit_s": instance.limits["cpu_time_limit_s"],
        "seed": seed,
    }
    problem = Problem(init)
    oracle = Oracle(instance, use_true=True)
    evaluator = LocalEvaluator(oracle, budget)
    cpu_start = time.process_time()
    assign, prio = program.solve(problem, evaluator, random.Random(seed))
    cpu_used = time.process_time() - cpu_start
    result = oracle.evaluate(assign, prio, count=False)
    if not result.feasible:
        raise RuntimeError(f"{instance.id}: solver returned an infeasible schedule")
    anchors = public.get("anchors")
    q_score = quality(result.fitness, anchors) if anchors else math.nan
    violation = violation_measure(result.metrics, instance.weights.get("lambda", 3.0))
    refs = public.get("compliance_refs")
    k_score = compliance(violation, refs) if refs else math.nan
    weights, bounds = instance.weights, instance.bounds
    components = {
        "makespan": weights["makespan"] * result.metrics["makespan"] / bounds["makespan_norm"],
        "cost": weights["cost"] * result.metrics["cost"] / bounds["cost_norm"],
        "imbalance": weights["imbalance"] * result.metrics["di"],
        "sla": weights.get("sla", 0.0) * result.metrics.get("sla", 0.0),
        "penalty": weights.get("lambda", 3.0) * result.metrics.get("penalty", 0.0),
    }
    return {
        "fitness": result.fitness,
        "q": q_score,
        "k": k_score,
        "fe": evaluator.used,
        "cpu_limit": instance.limits["cpu_time_limit_s"],
        "cpu_used": cpu_used,
        "metrics": result.metrics,
        "components": components,
        "checkpoints": {
            key: evaluator.checkpoints.get(key, min(evaluator.best_fitness, result.fitness))
            for key in ("10%", "25%", "50%")
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3])
    parser.add_argument("--instances", nargs="+",
                        default=["P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T"])
    args = parser.parse_args()
    print("instance  median fitness [random / heuristic / GA / BKS]   Q  S  E  K  total")
    for code in args.instances:
        rows = [run_one(KIT / "instances" / f"{code}.json", seed) for seed in args.seeds]
        fits = [row["fitness"] for row in rows]
        ks = [row["k"] for row in rows]
        mean = statistics.mean(fits)
        sd = statistics.pstdev(fits)
        cv = sd / mean if mean else 0.0
        public = json.loads((KIT / "instances" / f"{code}.json").read_text(encoding="utf-8"))
        anchors = public["anchors"]
        q = quality(statistics.median(fits), anchors)
        s = stability(fits)
        e = efficiency([row["checkpoints"] for row in rows], anchors)
        k = statistics.mean(ks)
        total = 0.60 * q + 0.10 * s + 0.15 * e + 0.15 * k
        refs = [anchors[key] for key in ("A0", "A1", "A2", "A3")]
        print(f"{code:8} {statistics.median(fits):.6f} "
              f"[{refs[0]:.3f} / {refs[1]:.3f} / {refs[2]:.3f} / {refs[3]:.3f}] "
              f"{q:5.1f} {s:5.1f} {e:5.1f} {k:5.1f} {total:6.1f} "
              f"(mean={mean:.6f}, CV={100*cv:.2f}%, FE={statistics.mean(row['fe'] for row in rows):.0f})")
        metrics = {
            key: statistics.mean(row["metrics"].get(key, 0.0) for row in rows)
            for key in ("makespan", "cost", "di", "sla", "sla_violations",
                        "avg_tardiness", "penalty")
        }
        print("  mean metrics: "
              + ", ".join(f"{key}={value:.5g}" for key, value in metrics.items()))
        components = {
            key: statistics.mean(row["components"][key] for row in rows)
            for key in ("makespan", "cost", "imbalance", "sla", "penalty")
        }
        print("  weighted fitness terms: "
              + ", ".join(f"{key}={value:.5g}" for key, value in components.items()))
        print(f"  CPU: mean={statistics.mean(row['cpu_used'] for row in rows):.2f}s "
              f"/ limit={rows[0]['cpu_limit']}s")


if __name__ == "__main__":
    main()
