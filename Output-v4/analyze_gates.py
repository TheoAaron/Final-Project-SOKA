"""Compare v4 variants with the saved v2 five-seed R1 result."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "Output-v2"
V4 = ROOT / "Output-v4"


def load_result(folder: Path, prefix: str) -> dict | None:
    matches = sorted(folder.glob(f"{prefix}_seeds1-2-3-4-5*taskscaled.json"))
    if not matches:
        return None
    return json.loads(matches[-1].read_text(encoding="utf-8"))


def compare(name: str, candidate: dict, baseline: dict) -> dict:
    baseline_by_instance = {
        row["instance"]: row for row in baseline["summary"]
    }
    per_instance = {}
    for row in candidate["summary"]:
        reference = baseline_by_instance[row["instance"]]
        per_instance[row["instance"]] = {
            metric: row[metric] - reference[metric]
            for metric in ("Q", "S", "E", "K", "total")
        }
    delta_total = candidate["overall"]["total"] - baseline["overall"]["total"]
    delta_stability = candidate["overall"]["S"] - baseline["overall"]["S"]
    worst_instance = min(
        values["total"] for values in per_instance.values()
    )
    return {
        "variant": name,
        "overall": candidate["overall"],
        "delta_total_vs_r1": delta_total,
        "delta_stability_vs_r1": delta_stability,
        "worst_instance_delta_total": worst_instance,
        "adopt_gate": (
            delta_total >= 1.0 and delta_stability >= -3.0
            and worst_instance >= -1.5
        ),
        "per_instance_delta": per_instance,
    }


if __name__ == "__main__":
    baseline = load_result(V2, "r1")
    if baseline is None:
        raise FileNotFoundError("missing Output-v2 five-seed R1 result")
    reports = []
    for variant in ("clh", "clh-lns", "lns-no2opt", "lns-2opt"):
        candidate = load_result(V4, variant)
        if candidate is not None:
            reports.append(compare(variant, candidate, baseline))
    output = V4 / "gating_comparison.json"
    output.write_text(json.dumps(reports, indent=2), encoding="utf-8")
    print(json.dumps(reports, indent=2))
