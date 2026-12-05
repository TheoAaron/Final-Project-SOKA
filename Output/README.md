# Local experiment outputs

`run_all.py` writes one JSON file with per-seed metrics and one CSV with
per-run summary metrics. The default experiment command is:

```powershell
& "C:/Users/Theodorus Aaron/AppData/Local/Programs/Python/Python39/python.exe" run_all.py --seeds 1 2 3 4 5 --fe-delay-ms 5 --variant core
```

Optional experiment variants are `p5` (fixed lognormal estimate scenarios),
`p6` (extra SLA ranking weight 0.3), `p5-p6`, and `no2opt`. Do not replace the
production defaults based on one seed; compare five-seed fitness, total score,
stability, and runtime first.

`validate_incremental.py` checks move scores against `Problem.surrogate` and
verifies undo/RAM invariants. `validate_scale.py` is a synthetic 1,000-task /
64-VM runtime and feasibility smoke test; it does not use or validate hidden
actual task lengths. Generated data files record their parameters.

The final core sweep is `core_seeds1-2-3-4-5_delay5ms.json` and
`core_seeds1-2-3-4-5_delay5ms.csv`. `incremental_validation.json` and
`scale_1000x64.json` contain the latest local validation results.
`pre_k_adjust_*`, `pre_dynamic_sa_*`, `pre_sa_budget_floor_*`, and
`pre_nominal_sa_floor_*` preserve comparison runs. The selected adaptive
deadline run is `pre_sa_budget_floor_*`, copied to the final `core_*` files.

The final five-seed sweep was run with the `core` variant. Optional `p5`, `p6`,
`p5-p6`, and `no2opt` variants are available for experiments but were not used
to select the submitted configuration.
