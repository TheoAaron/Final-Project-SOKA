"""Sparse task-length identification diagnostics with local Oracle truth."""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(ROOT / "Output-v3"))

import program
from identify_lab import load_problem
from soka.oracle import Oracle, round_sig


def identify(code: str, seed: int, emulated_delay_ms: float):
    instance, problem = load_problem(code, seed)
    plan = program._calibration_plan(problem)
    if plan is None:
        return {
            "instance": code,
            "seed": seed,
            "status": "insufficient_budget",
        }
    count, active_count, pfrac, max_iterations = plan
    active = np.argsort(problem.est_length)[-active_count:]
    eligible = [problem.eligible_vms(task) for task in range(problem.n)]
    rng = random.Random(seed)
    start_cpu, start_wall = time.process_time(), time.perf_counter()
    schedules = program._calibration_probes(
        problem, count, rng, eligible, active_indices=active, pfrac=pfrac
    )
    oracle = Oracle(instance, use_true=True)
    records = []
    for assignment, priority in schedules:
        if emulated_delay_ms:
            time.sleep(emulated_delay_ms / 1000.0)
        result = oracle.evaluate(assignment, priority, count=False)
        if result.feasible and math.isfinite(result.fitness):
            records.append((
                assignment, priority, round_sig(result.fitness)
            ))
    probe_cpu = time.process_time() - start_cpu
    probe_wall = time.perf_counter() - start_wall
    order = np.random.default_rng(seed ^ 0x4C48).permutation(len(records))
    validation_count = max(3, int(math.ceil(0.15 * len(records))))
    validation_ids = set(map(int, order[:validation_count]))
    training = [
        row for index, row in enumerate(records) if index not in validation_ids
    ]
    validation = [records[int(index)] for index in order[:validation_count]]
    fit_start_cpu, fit_start_wall = time.process_time(), time.perf_counter()
    fitted, fit_info = program._fit_task_errors(
        problem,
        training,
        sigma_n=1.5e-3,
        prior_sigma=0.35,
        max_iter=max_iterations,
        active_indices=active,
        cpu_deadline=fit_start_cpu + 0.25 * problem.cpu_limit_s,
    )
    calibrated, validation_info = program._calibration_validation(
        problem, validation, fitted, active_indices=active
    )
    fit_cpu = time.process_time() - fit_start_cpu
    fit_wall = time.perf_counter() - fit_start_wall
    true_errors = (
        np.asarray(instance.true_lengths(), dtype=float)
        / np.asarray(problem.est_length, dtype=float) - 1.0
    )
    errors = calibrated[active]
    truth = true_errors[active]
    correlation = float(np.corrcoef(errors, truth)[0, 1]) \
        if np.std(errors) > 0 and np.std(truth) > 0 else 0.0
    residuals = np.asarray([
        record[2] - program._batch_model(
            problem,
            np.asarray([record[0]]),
            np.asarray([record[1]]),
            np.asarray(problem.est_length) * (1.0 + calibrated),
        )[0]
        for record in validation
    ])
    return {
        "instance": code,
        "seed": seed,
        "tasks": problem.n,
        "probe_target": count,
        "probes_evaluated": len(records),
        "parameterized_tasks": active_count,
        "pfrac": pfrac,
        "fit_iterations": fit_info["iterations"],
        "accepted": validation_info["accepted"],
        "validation_rmse_before": validation_info["validation_rmse_before"],
        "validation_rmse_after": validation_info["validation_rmse_after"],
        "validation_residual_rmse": float(np.sqrt(np.mean(residuals ** 2))),
        "parameterized_error_correlation": correlation,
        "parameterized_error_rmse": float(
            np.sqrt(np.mean((errors - truth) ** 2))
        ),
        "beta": validation_info["beta"],
        "probe_cpu_s": probe_cpu,
        "probe_wall_s": probe_wall,
        "fit_cpu_s": fit_cpu,
        "fit_wall_s": fit_wall,
        "cpu_limit_s": problem.cpu_limit_s,
        "wall_limit_s": problem.time_limit_s,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instances", nargs="+", default=[
        "P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T",
    ])
    parser.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3, 4, 5])
    parser.add_argument("--delay-ms", type=float, default=0.0)
    parser.add_argument("--realistic-delay", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "Output-v4" / "sparse_identification.json")
    args = parser.parse_args()
    rows = []
    for code in args.instances:
        instance_data = json.loads(
            (KIT / "instances" / f"{code}.json").read_text(encoding="utf-8")
        )
        task_count = len(instance_data["tasks"])
        delay_ms = args.delay_ms
        if args.realistic_delay:
            delay_ms = (
                15.0 if task_count >= 1000 else 13.0 if task_count >= 800
                else 9.0 if task_count >= 600 else 7.5 if task_count >= 500
                else 4.5
            )
        for seed in args.seeds:
            row = identify(code, seed, delay_ms)
            rows.append(row)
            print(json.dumps(row, sort_keys=True))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
