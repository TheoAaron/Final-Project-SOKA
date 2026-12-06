"""Measure local evaluator batching for 256 unique schedules on P-G-N."""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Dataset" / "soka-kit"))

from soka.instance import Instance
from soka.oracle import Oracle
import program
from run_all import LocalEvaluator
from soka_sdk import Problem


def build_schedules(problem, seed: int, count: int):
    rng = random.Random(seed)
    state = program.ScheduleState(problem, *program._edd_mct(problem))
    urgent = program._urgent_tasks(problem)
    schedules = []
    seen = {state.key()}
    attempts = 0
    while len(schedules) < count and attempts < count * 100:
        attempts += 1
        move = program._random_move(problem, state, rng, urgent)
        undo = program._apply_move(state, move)
        if undo is None:
            continue
        key = state.key()
        if key not in seen:
            seen.add(key)
            schedules.append(state.schedule())
        program._undo_move(state, undo)
    if len(schedules) != count:
        raise RuntimeError(f"generated only {len(schedules)}/{count} unique schedules")
    return schedules


def main():
    instance = Instance.load(ROOT / "Dataset" / "soka-kit" / "instances" / "P-G-N.json")
    problem = Problem({
        "instance": instance.public_dict(),
        "budget": 1200,
        "time_limit_s": 50,
        "cpu_limit_s": 25,
        "seed": 2026,
    })
    schedules = build_schedules(problem, 2026, 256)
    rows = []
    for batch_size in (1, 16, 64, 256):
        evaluator = LocalEvaluator(Oracle(instance, use_true=True), 256, 0.009)
        call_times = []
        for start in range(0, len(schedules), batch_size):
            batch = schedules[start:start + batch_size]
            started = time.perf_counter()
            evaluator(batch)
            call_times.append(time.perf_counter() - started)
        total_s = sum(call_times)
        row = {
            "batch_size": batch_size,
            "FE": evaluator.used,
            "calls": len(call_times),
            "total_wall_s": total_s,
            "mean_ms_per_call": 1000.0 * total_s / len(call_times),
            "mean_ms_per_FE": 1000.0 * total_s / evaluator.used,
            "timing_scope": "local Python Oracle + emulated 9 ms/FE; excludes judge IPC",
        }
        rows.append(row)
        print(
            "[latency-probe] "
            f"B={batch_size} calls={row['calls']} FE={row['FE']} "
            f"mean_call={row['mean_ms_per_call']:.3f}ms "
            f"mean_FE={row['mean_ms_per_FE']:.3f}ms",
            file=sys.stderr,
        )
    output = ROOT / "Output-v2" / "latency_probe.json"
    output.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
