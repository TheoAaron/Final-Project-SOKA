"""Verify Moore-Hodgson and incremental moves against the SDK surrogate."""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(KIT))

import program
from soka.instance import Instance
from soka_sdk import Problem


def main():
    reports = []
    for code in ("P-G-T", "P-R-T", "P-S-T"):
        instance = Instance.load(KIT / "instances" / f"{code}.json")
        problem = Problem({
            "instance": instance.public_dict(),
            "budget": int(instance.limits["budget_fe"]),
            "time_limit_s": float(instance.limits["wall_time_limit_s"]),
            "cpu_limit_s": float(instance.limits["cpu_time_limit_s"]),
            "seed": 917,
        })
        rng = random.Random(917)
        state = program.ScheduleState(problem, *program._edd_mct(problem))
        eligible = [problem.eligible_vms(task) for task in range(problem.n)]
        operators = ("relocate", "swap", "reverse", "adjacent", "or_opt", "mh_repair")
        max_error = 0.0
        applied = 0
        undone = 0
        started = time.perf_counter()
        for _ in range(500):
            operator = rng.choice(operators)
            move = program._random_move_for_operator(
                problem, state, rng, program._urgent_tasks(problem), eligible,
                operator, 1.3,
            )
            old_key = state.key()
            old_fitness = state.fitness
            undo = program._apply_move(state, move)
            if undo is None:
                continue
            assign, prio = state.schedule()
            error = abs(state.fitness - problem.surrogate(assign, prio))
            max_error = max(max_error, error)
            if error > 1e-9:
                raise AssertionError(f"{code}: incremental mismatch {error}")
            if any(not problem.eligible(task, vm) for task, vm in enumerate(state.assign)):
                raise AssertionError(f"{code}: RAM-ineligible move {move}")
            applied += 1
            if rng.random() < 0.5:
                program._undo_move(state, undo)
                undone += 1
                if state.key() != old_key or state.fitness != old_fitness:
                    raise AssertionError(f"{code}: undo did not restore the old state")

        rho_errors = {}
        for rho in (1.0, 1.15, 1.3, 1.5):
            repaired = program._mh_reordered_state(state, rho)
            assign, prio = repaired.schedule()
            error = abs(repaired.fitness - problem.surrogate(assign, prio))
            rho_errors[str(rho)] = error
            if error > 1e-9:
                raise AssertionError(f"{code}: rho={rho} mismatch {error}")
        reports.append({
            "instance": code,
            "moves": applied,
            "undos": undone,
            "max_abs_fitness_error": max_error,
            "rho_surrogate_errors": rho_errors,
            "wall_s": time.perf_counter() - started,
        })
    path = ROOT / "Output-v2" / "incremental_validation.json"
    path.write_text(json.dumps(reports, indent=2), encoding="utf-8")
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    main()
