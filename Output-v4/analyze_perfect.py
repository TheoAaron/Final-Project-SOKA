"""Summarize controlled perfect-information operator ablations."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "Output-v4" / "perfect_board.json"


def main():
    rows = json.loads(RESULTS.read_text(encoding="utf-8"))
    by_instance = {}
    for row in rows:
        by_instance.setdefault(row["instance"], {})[row["variant"]] = row
    report = {}
    replacement_passes = 0
    combined_wins = 0
    combined_deltas = []
    for instance, variants in by_instance.items():
        baseline = variants["r1"]
        no2opt = variants["lns-no2opt"]
        combined = variants["lns-2opt"]
        no2opt_delta = no2opt["q"] - baseline["q"]
        combined_delta = combined["q"] - baseline["q"]
        target = 95.0 if instance == "P-G-N" else (
            94.3 if instance == "P-S-N" else None
        )
        replacement_pass = no2opt["q"] >= baseline["q"]
        if replacement_pass:
            replacement_passes += 1
        if combined_delta > 0.0:
            combined_wins += 1
        combined_deltas.append(combined_delta)
        report[instance] = {
            "r1_2opt_Q": baseline["q"],
            "no2opt_Q": variants["no2opt"]["q"],
            "lns_no2opt_Q": no2opt["q"],
            "lns_2opt_Q": combined["q"],
            "lns_no2opt_delta_vs_r1": no2opt_delta,
            "lns_2opt_delta_vs_r1": combined_delta,
            "replacement_threshold_Q": target,
            "replacement_vs_r1_pass": replacement_pass,
            "known_handout_threshold_pass": (
                no2opt["q"] >= target if target is not None else None
            ),
            "lns_evaluated": combined["lns_evaluated"],
            "lns_wins": combined["lns_wins"],
        }
    summary = {
        "instances": report,
        "lns_no2opt_matches_or_beats_r1_count": replacement_passes,
        "lns_2opt_instance_wins": combined_wins,
        "two_opt_replacement_gate": replacement_passes >= 4,
        "mean_lns_2opt_delta_vs_r1": sum(combined_deltas) / max(
            1, len(combined_deltas)
        ),
        "adopt_lns_alongside_two_opt": (
            sum(combined_deltas) / max(1, len(combined_deltas)) > 0.0
            and combined_wins >= 4
        ),
    }
    output = ROOT / "Output-v4" / "perfect_board_analysis.json"
    output.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
