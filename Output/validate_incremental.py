"""Verify random incremental moves against the SDK surrogate."""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(ROOT))

from soka.instance import Instance
from soka_sdk import Problem

import program


def main():
    rows = []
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
        assign, prio = program._edd_mct(problem)
        state = program.ScheduleState(problem, assign, prio)
        urgent = program._urgent_tasks(problem)
        max_error = 0.0
        applied = 0
        undone = 0
        started = time.perf_counter()
        for _ in range(500):
            old_key = state.key()
            old_fitness = state.fitness
            move = program._random_move(problem, state, rng, urgent)
            undo = program._apply_move(state, move)
            if undo is None:
                continue
            candidate_assign, candidate_prio = state.schedule()
            error = abs(state.fitness - problem.surrogate(candidate_assign, candidate_prio))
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
                    raise AssertionError(f"{code}: undo did not restore the previous state")
        rows.append({
            "instance": code,
            "moves": applied,
            "undos": undone,
            "max_abs_fitness_error": max_error,
            "wall_s": time.perf_counter() - started,
        })
    output = ROOT / "Output" / "incremental_validation.json"
    output.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
