# SOKA v3 outputs

The v3 experiment adds an optional calibrated-length heuristic (CLH) to the
existing hybrid simulated annealing + 2-opt solver. The production default
remains R1 (`use_clh=False`): neither CLH variant passed the required
five-seed +1.0 total-score gate.

## Final five-seed comparison

| Variant | Total | Stability | Delta total vs R1 | Synthetic fallback | Adopted |
|---|---:|---:|---:|---|---|
| R1 reference | 83.95 | 96.90 | — | — | Yes |
| CLH | 84.64 | 96.39 | +0.69 | Fail | No |
| CLH-online | 84.80 | 94.16 | +0.85 | Pass | No |

CLH-online passes the stability and P-R fallback gates but misses the +1.0
overall improvement requirement. CLH-only also misses the Synthetic fallback
limit. Keep R1 as the default; do not infer hidden-instance or global-optimum
performance from these local public-instance tests.

## Files

- `clh_seeds1-2-3-4-5_delaytaskscaled.json` and
  `clh-online_seeds1-2-3-4-5_delaytaskscaled.json`: per-seed fitness,
  checkpoints, FE, CPU/wall, probe counts, fit status, and local-oracle error
  correlations.
- `gating_comparison.json`: machine-readable adoption and P-R fallback gates.
- `identify_lab.py`: offline identification experiments; this script may read
  local Oracle truth for diagnosis. `program.py` does not read oracle files.
- `pr_saturated_all_reassign.json`: P-R-N saturation experiment.
- `validate_calibration.py` and `calibration_model_validation.json`: fitness,
  incremental-state, RAM-eligibility, and gradient checks.
- `validate_scale.py` and `scale_1000x64.json`: 1,000-task / 64-VM fallback
  and runtime-guard check.

## Reproduce

Run from the repository root with the project Python environment (NumPy and
the SDK must be available; replace `python` below if it resolves to another
interpreter):

```powershell
python run_all.py --variant clh --seeds 1 2 3 4 5 --realistic-fe-delay --output-dir Output-v3
python run_all.py --variant clh-online --seeds 1 2 3 4 5 --realistic-fe-delay --output-dir Output-v3
python Output-v3\analyze_gates.py
```

The runner uses the kit's local Oracle in-process and task-scaled emulated FE
latency. It does not validate official judge IPC/sandbox latency; the official
server Test run and H-* instances were unavailable in this workspace.
