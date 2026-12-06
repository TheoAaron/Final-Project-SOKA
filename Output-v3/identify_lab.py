"""Offline task-length identification experiments using local Oracle truth."""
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

import program
from soka.instance import Instance
from soka.oracle import Oracle, round_sig
from soka_sdk import Problem


DEFAULT_INSTANCES = ("P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T")


def load_problem(code: str, seed: int):
    instance = Instance.load(KIT / "instances" / f"{code}.json")
    problem = Problem({
        "instance": instance.public_dict(),
        "budget": int(instance.limits["budget_fe"]),
        "time_limit_s": float(instance.limits["wall_time_limit_s"]),
        "cpu_limit_s": float(instance.limits["cpu_time_limit_s"]),
        "seed": seed,
    })
    return instance, problem


def generate_probes(
    problem, count, seed, pfrac, single_core_only=False, probe_style="random",
):
    rng = random.Random(seed)
    base_assign, _ = program._greedy_variant(problem, "long")
    priorities = list(problem.deadline) if problem.deadline is not None \
        else list(range(problem.n))
    eligible = [problem.eligible_vms(task) for task in range(problem.n)]
    schedules = []
    seen = set()
    attempts = 0
    candidate_target = count * 4 if probe_style == "saturated" else count
    max_attempts = max(100, candidate_target * 20)
    while len(schedules) < candidate_target and attempts < max_attempts:
        attempts += 1
        assignment = list(base_assign)
        changed = 0
        for task, old_vm in enumerate(base_assign):
            if single_core_only and problem.pes[old_vm] != 1:
                continue
            probability = (
                1.0 if probe_style == "saturated"
                else rng.uniform(0.3 * pfrac, pfrac)
            )
            if rng.random() >= probability:
                continue
            targets = [
                vm for vm in eligible[task]
                if vm != old_vm
                and (not single_core_only or problem.pes[vm] == 1)
            ]
            if targets:
                if probe_style == "saturated":
                    targets.sort(key=lambda vm: problem.mips[vm])
                    assignment[task] = rng.choice(
                        targets[:max(1, (len(targets) + 2) // 3)]
                    )
                else:
                    assignment[task] = rng.choice(targets)
                changed += 1
        if changed == 0:
            continue
        key = tuple(assignment)
        if key in seen:
            continue
        seen.add(key)
        score = 0
        if probe_style == "saturated":
            state = program.ScheduleState(
                problem, assignment, priorities, [problem.est_length]
            )
            score = sum(part[5] for part in state.parts[0])
        schedules.append((score, assignment, priorities.copy()))
    if probe_style == "saturated":
        schedules.sort(key=lambda row: row[0], reverse=True)
    return [(assign, priorities) for _, assign, priorities in schedules[:count]]


def run_configuration(args, code, ratio, pfrac, sigma_n, loss, single_core_only):
    instance, problem = load_problem(code, args.seed)
    count = min(int(round(ratio * problem.n)), int(0.30 * problem.budget))
    schedules = generate_probes(
        problem, count, args.seed, pfrac, single_core_only=single_core_only,
        probe_style=args.probe_style,
    )
    probe_late_fraction = None
    probe_late_fraction_std = None
    if problem.deadline is not None and schedules:
        late_fractions = np.asarray([
            sum(part[5] for part in program.ScheduleState(
                problem, assignment, priority, [problem.est_length]
            ).parts[0]) / problem.n
            for assignment, priority in schedules
        ])
        probe_late_fraction = float(np.mean(late_fractions))
        probe_late_fraction_std = float(np.std(late_fractions))
    probe_delay_s = max(0.0, args.delay_ms) / 1000.0
    oracle_start_cpu = time.process_time()
    oracle_start_wall = time.perf_counter()
    oracle = Oracle(instance, use_true=True)
    records = []
    for assignment, priority in schedules:
        if probe_delay_s:
            time.sleep(probe_delay_s)
        actual = oracle.evaluate(assignment, priority, count=False)
        if actual.feasible and math.isfinite(actual.fitness):
            records.append((assignment, priority, round_sig(actual.fitness)))
    report = fit_records(problem, instance, records, args, sigma_n, loss)
    schedule_count = len(schedules)
    probe_cpu = max(
        0.0, time.process_time() - oracle_start_cpu - report["fit_cpu_s"]
    )
    probe_wall = time.perf_counter() - oracle_start_wall - report["fit_wall_s"]
    report.update({
        "instance": code,
        "tasks": problem.n,
        "vms": problem.m,
        "seed": args.seed,
        "N_over_n": ratio,
        "pfrac": pfrac,
        "sigma_n": sigma_n,
        "loss": loss,
        "single_core_only": single_core_only,
        "probe_style": args.probe_style,
        "probe_late_fraction": probe_late_fraction,
        "probe_late_fraction_std": probe_late_fraction_std,
        "ridge_init": args.ridge_init,
        "probe_FE": schedule_count,
        "emulated_delay_ms": args.delay_ms,
        "probe_cpu_s": probe_cpu,
        "probe_wall_s": probe_wall,
        "cpu_limit_s": problem.cpu_limit_s,
        "wall_limit_s": problem.time_limit_s,
    })
    return report


def fit_records(problem, instance, records, args, sigma_n, loss):
    indices = np.random.default_rng(args.seed).permutation(len(records))
    validation_count = max(3, int(math.ceil(0.15 * len(records))))
    validation = [records[int(index)] for index in indices[:validation_count]]
    training = [records[int(index)] for index in indices[validation_count:]]
    initial_errors = None
    if args.ridge_init:
        assignments = np.asarray([record[0] for record in training], dtype=np.int64)
        priorities = np.asarray([record[1] for record in training], dtype=float)
        actual = np.asarray([record[2] for record in training], dtype=float)
        predicted, jacobian = program._batch_model(
            problem, assignments, priorities, np.asarray(problem.est_length),
            with_jacobian=True,
        )
        scaled_jacobian = jacobian / sigma_n
        normal = scaled_jacobian.T @ scaled_jacobian
        normal.flat[::problem.n + 1] += 1.0 / (0.35 ** 2)
        rhs = scaled_jacobian.T @ ((actual - predicted) / sigma_n)
        initial_errors = np.clip(np.linalg.solve(normal, rhs), -0.8, 2.0)
    fit_start_cpu = time.process_time()
    fit_start_wall = time.perf_counter()
    errors, fit_info = program._fit_task_errors(
        problem, training, initial_errors=initial_errors, sigma_n=sigma_n,
        max_iter=args.iterations, loss=loss,
    )
    calibrated_errors, validation_info = program._calibration_validation(
        problem, validation, errors,
    )
    fit_cpu = time.process_time() - fit_start_cpu
    fit_wall = time.perf_counter() - fit_start_wall
    true_errors = np.asarray(instance.true_lengths(), dtype=float) \
        / np.asarray(problem.est_length, dtype=float) - 1.0
    corr = lambda values: float(np.corrcoef(values, true_errors)[0, 1]) \
        if np.std(values) > 0.0 and np.std(true_errors) > 0.0 else 0.0
    return {
        "probes": len(records),
        "train_observations": len(training),
        "validation_observations": len(validation),
        "fit_iterations": fit_info["iterations"],
        "fit_final_damping": fit_info["damping"],
        "fit_cpu_s": fit_cpu,
        "fit_wall_s": fit_wall,
        "fit_error_correlation": corr(errors),
        "accepted_error_correlation": corr(calibrated_errors),
        "fit_error_rmse": float(np.sqrt(np.mean((errors - true_errors) ** 2))),
        "accepted_error_rmse": float(
            np.sqrt(np.mean((calibrated_errors - true_errors) ** 2))
        ),
        **validation_info,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instances", nargs="+", default=list(DEFAULT_INSTANCES))
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--ratio", type=float, default=1.5)
    parser.add_argument("--pfrac", type=float, default=0.6)
    parser.add_argument("--sigma-n", type=float, default=1e-3)
    parser.add_argument("--iterations", type=int, default=12)
    parser.add_argument("--loss", choices=("linear", "huber"), default="linear")
    parser.add_argument("--single-core-only", action="store_true")
    parser.add_argument(
        "--probe-style", choices=("random", "saturated"), default="random"
    )
    parser.add_argument("--ridge-init", action="store_true")
    parser.add_argument("--delay-ms", type=float, default=0.0)
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--sigma-grid", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "Output-v3" / "identification.json")
    args = parser.parse_args()

    sigmas = (0.0005, 0.001, 0.003) if args.sigma_grid else (args.sigma_n,)
    configs = [
        (ratio, pfrac, sigma_n)
        for ratio in ((1.0, 1.5, 2.0) if args.grid else (args.ratio,))
        for pfrac in ((0.3, 0.6) if args.grid else (args.pfrac,))
        for sigma_n in sigmas
    ]
    reports = []
    for code in args.instances:
        for ratio, pfrac, sigma_n in configs:
            report = run_configuration(
                args, code, ratio, pfrac, sigma_n, args.loss,
                args.single_core_only,
            )
            reports.append(report)
            print(json.dumps(report, sort_keys=True))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(reports, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
