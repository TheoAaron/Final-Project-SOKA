"""Check calibrated-length fitness and smooth-region Jacobians."""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "Dataset" / "soka-kit"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(ROOT / "Output-v3"))

import program
from identify_lab import generate_probes, load_problem


def validate(code: str) -> dict:
    _, problem = load_problem(code, 1)
    schedules = generate_probes(problem, 12, 731, 0.6)
    assignments = np.asarray([assign for assign, _ in schedules])
    priorities = np.asarray([prio for _, prio in schedules])
    base = np.asarray(problem.est_length, dtype=float)
    rng = np.random.default_rng(2026)
    calibrated = base * (1.0 + rng.normal(0.0, 0.15, problem.n))
    max_score_error = 0.0
    for lengths in (base, calibrated):
        predicted = program._batch_model(
            problem, assignments, priorities, lengths
        )
        reference = np.asarray([
            program.ScheduleState(
                problem, assign, prio, [lengths.tolist()]
            ).objective
            for assign, prio in schedules
        ])
        max_score_error = max(
            max_score_error, float(np.max(np.abs(predicted - reference)))
        )
        assert max_score_error < 1e-10, (code, max_score_error)

    state = program.ScheduleState(
        problem, schedules[0][0], schedules[0][1], [calibrated.tolist()]
    )
    random_state = random.Random(2027)
    eligible_vms = [problem.eligible_vms(task) for task in range(problem.n)]
    urgent = program._urgent_tasks(problem, calibrated)
    max_incremental_error = 0.0
    checked_moves = 0
    for _ in range(60):
        move = program._random_move(
            problem, state, random_state, urgent, eligible_vms
        )
        undo = program._apply_move(state, move)
        if undo is None:
            continue
        assign, priority = state.schedule()
        reference = program.ScheduleState(
            problem, assign, priority, [calibrated.tolist()]
        ).objective
        max_incremental_error = max(
            max_incremental_error, abs(state.objective - reference)
        )
        assert all(
            problem.eligible(task, vm) for task, vm in enumerate(state.assign)
        ), code
        program._undo_move(state, undo)
        checked_moves += 1
    assert checked_moves > 0 and max_incremental_error < 1e-10, (
        code, checked_moves, max_incremental_error
    )

    problem.deadline = [-1e9] * problem.n
    problem.weights = {
        **problem.weights,
        "makespan": 0.0,
        "cost": 0.0,
        "imbalance": 0.0,
        "response": 0.0,
        "sla": 1.0,
        "lambda": 0.0,
    }
    _, jacobian = program._batch_model(
        problem, assignments[:1], priorities[:1], base, with_jacobian=True
    )
    direction = rng.normal(size=problem.n)
    direction /= np.linalg.norm(direction)
    epsilon = 1e-3
    plus = program._batch_model(
        problem, assignments[:1], priorities[:1],
        base * (1.0 + epsilon * direction),
    )[0]
    minus = program._batch_model(
        problem, assignments[:1], priorities[:1],
        base * (1.0 - epsilon * direction),
    )[0]
    finite_difference = (plus - minus) / (2.0 * epsilon)
    analytic = float(jacobian[0] @ direction)
    gradient_error = abs(finite_difference - analytic)
    assert gradient_error < 1e-6, (code, gradient_error)
    return {
        "instance": code,
        "max_fitness_error": max_score_error,
        "incremental_moves": checked_moves,
        "max_incremental_error": max_incremental_error,
        "smooth_sla_gradient_error": gradient_error,
    }


if __name__ == "__main__":
    results = [validate(code) for code in ("P-G-N", "P-R-N", "P-S-T")]
    output = ROOT / "Output-v3" / "calibration_model_validation.json"
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
