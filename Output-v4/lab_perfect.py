"""Perfect-information and operator-ablation board using local Oracle truth."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run_all


INSTANCES = ("P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T")
VARIANTS = ("r1", "no2opt", "lns-no2opt", "lns-2opt")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", nargs="+", type=int, default=[1])
    parser.add_argument("--instances", nargs="+", default=list(INSTANCES))
    parser.add_argument("--variants", nargs="+", default=list(VARIANTS))
    parser.add_argument("--output", type=Path, default=ROOT / "Output-v4" / "perfect_board.json")
    args = parser.parse_args()

    rows = []
    for code in args.instances:
        instance_path = run_all.KIT / "instances" / f"{code}.json"
        task_count = len(json.loads(instance_path.read_text(encoding="utf-8"))["tasks"])
        delay_s = (
            0.015 if task_count >= 1000 else 0.013 if task_count >= 800
            else 0.009 if task_count >= 600 else 0.0075 if task_count >= 500
            else 0.0045 if task_count >= 300 else 0.0
        )
        for variant in args.variants:
            for seed in args.seeds:
                row = run_all.run_one(
                    instance_path, seed, delay_s, variant,
                    perfect_information=True,
                )
                rows.append(row)
                print(
                    f"{code} seed={seed} variant={variant} "
                    f"Q={row['q']:.2f} FE={row['fe']} "
                    f"CPU={row['cpu_used']:.2f}s wall={row['wall_used']:.2f}s"
                )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
