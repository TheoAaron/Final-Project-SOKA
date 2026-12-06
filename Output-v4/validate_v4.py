"""Focused tests for sparse calibration and the incremental LNS operator."""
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
from identify_lab import load_problem
from soka.oracle import Oracle


def validate_sparse_model(code: str):
    instance, problem = load_problem(code, 1)
    schedules = program._calibration_probes(
        problem, 48, random.Random(31),
        [problem.eligible_vms(i) for i in range(problem.n)],
    )
    active = np.argsort(problem.est_length)[-min(24, problem.n):]
    assignments = np.asarray([row[0] for row in schedules], dtype=np.int64)
    priorities = np.asarray([row[1] for row in schedules], dtype=float)
    lengths = np.asarray(problem.est_length, dtype=float)
    _, full_jacobian = program._batch_model(
        problem, assignments, priorities, lengths, with_jacobian=True
    )
    _, sparse_jacobian = program._batch_model(
        problem, assignments, priorities, lengths, with_jacobian=True,
        jacobian_indices=active,
    )
    assert sparse_jacobian.shape == (len(schedules), len(active))
    assert np.allclose(sparse_jacobian, full_jacobian[:, active], atol=1e-12)
    oracle = Oracle(instance, use_true=True)
    records = []
    for assignment, priority in schedules:
        result = oracle.evaluate(assignment, priority, count=False)
        if result.feasible:
            records.append((assignment, priority, result.fitness))
    fitted, info = program._fit_task_errors(
        problem, records, max_iter=3, active_indices=active,
        sigma_n=1.5e-3,
    )
    assert fitted.shape == (problem.n,)
    assert np.all(fitted[np.setdiff1d(np.arange(problem.n), active)] == 0.0)
    return {
        "instance": code,
        "jacobian_shape": list(sparse_jacobian.shape),
        "fit_iterations": info["iterations"],
        "nonzero_errors": int(np.count_nonzero(fitted)),
    }


def validate_lns(code: str):
    _, problem = load_problem(code, 2)
    assignment, priority = program._greedy_variant(problem, "long")
    state = program.ScheduleState(problem, assignment, priority)
    before_schedule = state.schedule()
    before_objective = state.objective
    rng = random.Random(2002)
    eligible = [problem.eligible_vms(i) for i in range(problem.n)]
    move = None
    for _ in range(10):
        move = program._lns_move(problem, state, rng, eligible, rho=1.15)
        if move is not None:
            break
    assert move is not None
    undo = program._apply_move(state, move)
    assert undo is not None
    assert all(
        problem.eligible(task, vm) for task, vm in enumerate(state.assign)
    )
    assign, prio = state.schedule()
    reference = program.ScheduleState(
        problem, assign, prio, state.lengths
    ).objective
    applied_error = abs(state.objective - reference)
    assert applied_error < 1e-10
    program._undo_move(state, undo)
    assert state.schedule() == before_schedule
    assert state.objective == before_objective
    return {
        "instance": code,
        "destroyed": len(move[2]),
        "affected_vms": len(move[1]),
        "incremental_error": applied_error,
        "undo_exact": state.schedule() == before_schedule,
    }


def main():
    results = {
        "sparse": [validate_sparse_model(code) for code in ("P-G-T", "P-R-N")],
        "lns": [validate_lns(code) for code in ("P-G-T", "P-S-T")],
    }
    output = ROOT / "Output-v4" / "validation_v4.json"
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
