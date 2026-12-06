"""Compare v3 variants with the saved v2 five-seed R1 result."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V2 = ROOT / "Output-v2"
V3 = ROOT / "Output-v3"


def load_result(folder: Path, prefix: str) -> dict | None:
    matches = sorted(folder.glob(f"{prefix}_seeds1-2-3-4-5*taskscaled.json"))
    if not matches:
        return None
    return json.loads(matches[-1].read_text(encoding="utf-8"))


def compare(candidate_name: str, candidate: dict, baseline: dict) -> dict:
    baseline_by_instance = {
        row["instance"]: row for row in baseline["summary"]
    }
    candidate_by_instance = {
        row["instance"]: row for row in candidate["summary"]
    }
    per_instance = {}
    for code, result in candidate_by_instance.items():
        reference = baseline_by_instance[code]
        per_instance[code] = {
            metric: result[metric] - reference[metric]
            for metric in ("Q", "S", "E", "K", "total")
        }
    total_delta = (
        candidate["overall"]["total"] - baseline["overall"]["total"]
    )
    stability_delta = (
        candidate["overall"]["S"] - baseline["overall"]["S"]
    )
    synthetic_fallback_ok = all(
        per_instance[code]["total"] >= -0.5
        for code in ("P-R-N", "P-R-T")
        if code in per_instance
    )
    return {
        "variant": candidate_name,
        "overall": candidate["overall"],
        "delta_total_vs_v2": total_delta,
        "delta_stability_vs_v2": stability_delta,
        "adopt_gate": total_delta >= 1.0 and stability_delta >= -3.0,
        "synthetic_fallback_gate": synthetic_fallback_ok,
        "per_instance_delta": per_instance,
    }


if __name__ == "__main__":
    baseline = load_result(V2, "r1")
    if baseline is None:
        raise FileNotFoundError("missing Output-v2 five-seed R1 result")
    reports = []
    for name in ("clh", "clh-online"):
        candidate = load_result(V3, name)
        if candidate is not None:
            reports.append(compare(name, candidate, baseline))
    output = V3 / "gating_comparison.json"
    output.write_text(json.dumps(reports, indent=2), encoding="utf-8")
    print(json.dumps(reports, indent=2))
