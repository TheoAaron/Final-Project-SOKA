"""Run the local solver across public instances and report anchor-relative results.

This in-process runner avoids the local judge's Unix-only preexec_fn on Windows;
it uses the same public Problem API and actual Oracle as the judge.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import statistics
import sys
import time
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

import numpy as np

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

    def __init__(self, oracle: Oracle, budget: int, fe_delay_s: float = 0.0):
        self.oracle = oracle
        self.budget = budget
        self.fe_delay_s = fe_delay_s
        self.used = 0
        self.best_fitness = math.inf
        self.best = None
        self.checkpoints = {}

    @property
    def remaining(self) -> int:
        return self.budget - self.used

    def __call__(self, solutions):
        results = []
        for assign, prio in solutions:
            if self.remaining <= 0:
                raise BudgetExhausted()
            if self.fe_delay_s:
                time.sleep(self.fe_delay_s)
            raw = self.oracle.evaluate(assign, prio, count=False)
            self.used += 1
            if raw.feasible and raw.fitness < self.best_fitness:
                self.best_fitness = raw.fitness
                self.best = (list(assign), list(prio))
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


def run_one(
    instance_path: Path, seed: int, fe_delay_s: float = 0.0,
    variant: str = "core", perfect_information: bool = False,
):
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
    if perfect_information:
        problem.est_length = np.asarray(instance.true_lengths(), dtype=float)
    oracle = Oracle(instance, use_true=True)
    evaluator = LocalEvaluator(oracle, budget, fe_delay_s)
    cpu_start = time.process_time()
    wall_start = time.perf_counter()
    logs = StringIO()
    variants = {
        "baseline": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": False,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
        },
        "r1": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
        },
        "v2": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
        },
        "clh": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
            "use_clh": True, "online_refit": False,
        },
        "clh-online": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
            "use_clh": True, "online_refit": True,
        },
        "clh-lns": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
            "use_clh": True, "online_refit": False, "use_lns": True,
        },
        "clh-online-lns": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
            "use_clh": True, "online_refit": True, "use_lns": True,
        },
        "lns-no2opt": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": True, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0, "use_lns": True,
        },
        "lns-2opt": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.45, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0, "use_lns": True,
        },
        "r2": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.12, "evaluator_ils": False,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
        },
        "r4": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.12, "evaluator_ils": True,
            "risk_sigma": 0.0, "risk_kappa": 1.0,
        },
        "r5": {
            "noise_scenarios": 0, "sla_extra_weight": 0.0,
            "disable_two_opt": False, "use_moore_hodgson": True,
            "sa_fraction": 0.12, "evaluator_ils": True,
            "risk_sigma": 0.3, "risk_kappa": 1.0,
        },
        "core": {"noise_scenarios": 0, "sla_extra_weight": 0.0, "disable_two_opt": False},
        "p5": {"noise_scenarios": 3, "sla_extra_weight": 0.0, "disable_two_opt": False},
        "p6": {"noise_scenarios": 0, "sla_extra_weight": 0.3, "disable_two_opt": False},
        "p5-p6": {"noise_scenarios": 3, "sla_extra_weight": 0.3, "disable_two_opt": False},
        "no2opt": {"noise_scenarios": 0, "sla_extra_weight": 0.0, "disable_two_opt": True},
    }
    program.EXPERIMENT_OPTIONS = variants[variant]
    with redirect_stderr(logs):
        assign, prio = program.solve(problem, evaluator, random.Random(seed))
    calibration = dict(program.LAST_CALIBRATION)
    estimated_errors = calibration.pop("error_estimates", None)
    if estimated_errors is not None:
        true_errors = np.asarray(instance.true_lengths(), dtype=float) \
            / np.asarray(problem.est_length, dtype=float) - 1.0
        parameterized_count = calibration.get(
            "parameterized_tasks", len(estimated_errors)
        )
        selected = np.argsort(problem.est_length)[-parameterized_count:]
        estimated_selected = np.asarray(estimated_errors)[selected]
        true_selected = true_errors[selected]
        if np.std(estimated_selected) > 0.0 and np.std(true_selected) > 0.0:
            calibration["error_correlation"] = float(np.corrcoef(
                estimated_selected, true_selected
            )[0, 1])
        else:
            calibration["error_correlation"] = 0.0
        calibration["error_rmse"] = float(np.sqrt(np.mean(
            (estimated_selected - true_selected) ** 2
        )))
    else:
        calibration["error_correlation"] = None
        calibration["error_rmse"] = None
    cpu_used = time.process_time() - cpu_start
    wall_used = time.perf_counter() - wall_start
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
    log = logs.getvalue()
    numeric = {
        key: (float(value) if "." in value else int(value))
        for key, value in re.findall(
            r"(SA_iterations|SA_proposals|SA_iter_s|local_samples|eval_calls|"
            r"eval_wall_s|eval_cpu_s|cpu_outside_eval_s|improving_FE|"
            r"improving_FE_pct|rho|lns_evaluated|lns_wins)=([0-9.]+)",
            log,
        )
    }
    return {
        "instance": instance.id,
        "seed": seed,
        "variant": variant,
        "perfect_information": perfect_information,
        "fitness": result.fitness,
        "q": q_score,
        "k": k_score,
        "fe": evaluator.used,
        "cpu_limit": instance.limits["cpu_time_limit_s"],
        "cpu_used": cpu_used,
        "wall_used": wall_used,
        "fe_delay_s": fe_delay_s,
        "SA_iterations": numeric.get("SA_iterations", 0),
        "SA_proposals": numeric.get("SA_proposals", 0),
        "SA_iter_s": numeric.get("SA_iter_s", 0.0),
        "local_samples": numeric.get("local_samples", 0),
        "eval_calls": numeric.get("eval_calls", 0),
        "eval_wall_s": numeric.get("eval_wall_s", 0.0),
        "eval_cpu_s": numeric.get("eval_cpu_s", 0.0),
        "cpu_outside_eval_s": numeric.get("cpu_outside_eval_s", 0.0),
        "improving_FE": numeric.get("improving_FE", 0),
        "improving_FE_pct": numeric.get("improving_FE_pct", 0.0),
        "rho": numeric.get("rho", 1.0),
        "lns_evaluated": numeric.get("lns_evaluated", 0),
        "lns_wins": numeric.get("lns_wins", 0),
        "calibration": calibration,
        "calibration_accepted": bool(calibration.get("accepted", False)),
        "calibration_reason": calibration.get("reason", "not_reported"),
        "calibration_probe_FE": calibration.get("probe_FE", 0),
        "calibration_probe_target": calibration.get("probe_target", 0),
        "calibration_parameterized_tasks": calibration.get(
            "parameterized_tasks", 0
        ),
        "calibration_probe_cpu_s": calibration.get("probe_cpu_s", 0.0),
        "calibration_fit_cpu_s": calibration.get("fit_cpu_s", 0.0),
        "calibration_probe_wall_s": calibration.get("probe_wall_s", 0.0),
        "calibration_fit_wall_s": calibration.get("fit_wall_s", 0.0),
        "calibration_error_correlation": calibration.get("error_correlation"),
        "calibration_error_rmse": calibration.get("error_rmse"),
        "calibration_refits": calibration.get("refits", 0),
        "solver_stderr": log.strip(),
        "metrics": result.metrics,
        "components": components,
        "checkpoints": {
            key: evaluator.checkpoints.get(key, min(evaluator.best_fitness, result.fitness))
            for key in ("10%", "25%", "50%")
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3, 4, 5])
    parser.add_argument("--instances", nargs="+",
                        default=["P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T"])
    parser.add_argument("--variant", choices=[
        "baseline", "r1", "v2", "clh", "clh-online", "clh-lns",
        "clh-online-lns", "lns-no2opt", "lns-2opt", "r2", "r4", "r5",
        "core", "p5", "p6", "p5-p6", "no2opt",
    ],
                        default="core")
    parser.add_argument("--fe-delay-ms", type=float, default=5.0)
    parser.add_argument("--realistic-fe-delay", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "Output")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    all_rows = []
    summary_rows = []
    delay_s = max(0.0, args.fe_delay_ms) / 1000.0
    print(f"variant={args.variant} seeds={args.seeds} "
          f"FE delay={'task-scaled' if args.realistic_fe_delay else f'{args.fe_delay_ms:g}ms'}")
    print("instance  median fitness [random / heuristic / GA / BKS]   Q  S  E  K  total   FE    CPU   wall-max   SA it/s  FE-improve")
    for code in args.instances:
        instance_path = KIT / "instances" / f"{code}.json"
        instance_public = json.loads(instance_path.read_text(encoding="utf-8"))
        task_count = len(instance_public["tasks"])
        instance_delay_s = (
            0.015 if task_count >= 1000 else 0.013 if task_count >= 800
            else 0.009 if task_count >= 600 else 0.0075 if task_count >= 500
            else 0.0045 if task_count >= 300 else delay_s
        ) if args.realistic_fe_delay else delay_s
        rows = [
            run_one(instance_path, seed, instance_delay_s, args.variant)
            for seed in args.seeds
        ]
        all_rows.extend(rows)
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
              f"{statistics.mean(row['fe'] for row in rows):5.0f} "
              f"{statistics.mean(row['cpu_used'] for row in rows):6.2f} "
              f"{max(row['wall_used'] for row in rows):9.2f} "
              f"{statistics.mean(row['SA_iter_s'] for row in rows):7.1f} "
              f"{statistics.mean(row['improving_FE_pct'] for row in rows):8.2f}%")
        print(f"  CV={100*cv:.3f}% mean fitness={mean:.6f}; "
              f"CPU max/limit={max(row['cpu_used'] for row in rows):.2f}/"
              f"{rows[0]['cpu_limit']:.0f}s; wall max/limit={max(row['wall_used'] for row in rows):.2f}/"
              f"{json.loads((KIT / 'instances' / f'{code}.json').read_text(encoding='utf-8'))['limits']['wall_time_limit_s']}s")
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
        print(f"  FE improvements: mean={statistics.mean(row['improving_FE'] for row in rows):.1f} "
              f"({statistics.mean(row['improving_FE_pct'] for row in rows):.2f}%); "
              f"SA proposals mean={statistics.mean(row['SA_iterations'] for row in rows):.0f}; "
              f"evaluator wall mean={statistics.mean(row['eval_wall_s'] for row in rows):.2f}s; "
              f"CPU outside evaluator mean="
              f"{statistics.mean(row['cpu_outside_eval_s'] for row in rows):.2f}s")
        calibration_rows = [row["calibration"] for row in rows]
        accepted = sum(bool(row.get("accepted")) for row in calibration_rows)
        correlations = [
            row["error_correlation"] for row in calibration_rows
            if row.get("error_correlation") is not None
        ]
        print(
            f"  calibration: accepted={accepted}/{len(rows)}, "
            f"mean probes={statistics.mean(row.get('probe_FE', 0) for row in calibration_rows):.0f}, "
            f"mean e-correlation="
            f"{statistics.mean(correlations):.3f}" if correlations else
            f"  calibration: accepted={accepted}/{len(rows)}, mean e-correlation=n/a"
        )
        summary_rows.append({
            "instance": code,
            "fitness_median": statistics.median(fits),
            "fitness_mean": mean,
            "fitness_cv_percent": 100 * cv,
            "Q": q, "S": s, "E": e, "K": k, "total": total,
            "FE_mean": statistics.mean(row["fe"] for row in rows),
            "CPU_mean_s": statistics.mean(row["cpu_used"] for row in rows),
            "CPU_max_s": max(row["cpu_used"] for row in rows),
            "wall_max_s": max(row["wall_used"] for row in rows),
            "SA_iterations_mean": statistics.mean(row["SA_iterations"] for row in rows),
            "SA_iter_s_mean": statistics.mean(row["SA_iter_s"] for row in rows),
            "improving_FE_mean": statistics.mean(row["improving_FE"] for row in rows),
            "improving_FE_pct_mean": statistics.mean(row["improving_FE_pct"] for row in rows),
            "lns_evaluated_mean": statistics.mean(
                row["lns_evaluated"] for row in rows
            ),
            "lns_wins_mean": statistics.mean(row["lns_wins"] for row in rows),
            "calibration_accepted_count": accepted,
            "calibration_probe_FE_mean": statistics.mean(
                row.get("probe_FE", 0) for row in calibration_rows
            ),
            "calibration_parameterized_tasks_mean": statistics.mean(
                row.get("parameterized_tasks", 0) for row in calibration_rows
            ),
            "calibration_probe_target_mean": statistics.mean(
                row.get("probe_target", 0) for row in calibration_rows
            ),
            "calibration_probe_cpu_mean_s": statistics.mean(
                row.get("probe_cpu_s", 0.0) for row in calibration_rows
            ),
            "calibration_fit_cpu_mean_s": statistics.mean(
                row.get("fit_cpu_s", 0.0) for row in calibration_rows
            ),
            "calibration_probe_wall_mean_s": statistics.mean(
                row.get("probe_wall_s", 0.0) for row in calibration_rows
            ),
            "calibration_fit_wall_mean_s": statistics.mean(
                row.get("fit_wall_s", 0.0) for row in calibration_rows
            ),
            "calibration_correlation_mean": statistics.mean(correlations)
            if correlations else None,
            "eval_calls_mean": statistics.mean(row["eval_calls"] for row in rows),
            "eval_wall_s_mean": statistics.mean(row["eval_wall_s"] for row in rows),
            "cpu_outside_eval_s_mean": statistics.mean(
                row["cpu_outside_eval_s"] for row in rows
            ),
        })
    overall = {
        key: statistics.mean(row[key] for row in summary_rows)
        for key in ("Q", "S", "E", "K", "total")
    }
    print("overall mean across instances: "
          + ", ".join(f"{key}={value:.2f}" for key, value in overall.items()))
    delay_label = "taskscaled" if args.realistic_fe_delay \
        else f"{args.fe_delay_ms:g}ms"
    prefix = f"{args.variant}_seeds{'-'.join(map(str, args.seeds))}_delay{delay_label}"
    (args.output_dir / f"{prefix}.json").write_text(
        json.dumps({"overall": overall, "summary": summary_rows, "runs": all_rows}, indent=2),
        encoding="utf-8",
    )
    columns = [
        "instance", "seed", "variant", "fitness", "q", "k", "fe", "cpu_used",
        "wall_used", "SA_iterations", "SA_proposals", "SA_iter_s", "local_samples",
        "eval_calls", "eval_wall_s", "eval_cpu_s", "cpu_outside_eval_s",
        "improving_FE", "improving_FE_pct", "rho", "fe_delay_s",
        "calibration_accepted", "calibration_reason", "calibration_probe_FE",
        "calibration_probe_cpu_s", "calibration_fit_cpu_s",
        "calibration_probe_wall_s", "calibration_fit_wall_s",
        "calibration_error_correlation", "calibration_error_rmse",
        "calibration_refits",
    ]
    with (args.output_dir / f"{prefix}.csv").open("w", encoding="utf-8", newline="") as stream:
        import csv
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: row.get(key) for key in columns} for row in all_rows)


if __name__ == "__main__":
    main()
