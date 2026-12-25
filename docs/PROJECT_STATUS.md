# Project status

Updated 25 December 2026. Submission deadline: 5 January 2027.

| Phase | State |
|---|---|
| 1. Data sources and foundation | Done |
| 2A. Historical backfill, forecast gap | Done |
| 2B. Validation and EDA | Done |
| 3A. Hopsworks connection and schemas | Done |
| 3B. Hopsworks write verification | Done |
| 3C. Full historical ingestion | Done |
| 3D. Automated ingestion | Built and run locally; **not yet running on GitHub** |
| Feature engineering, model training, agents, dashboard | Not started |

## Remote resources

Three offline Hudi feature groups, version 1, each with an SDK-created
materialization job. Reference groups:

| Group | Rows | UTC range | Table size |
|---|---|---|---|
| `weather_reference_hourly` (ERA5) | 25,992 | 2024-01-01 00:00 to 2026-12-18 23:00 | 2.2 MB |
| `air_quality_reference_hourly` (CAMS) | 26,112 | 2024-01-01 00:00 to 2026-12-23 23:00 | 1.3 MB |

`live_modelled_conditions` holds current modelled readings (9 test rows from
local runs on 25 December 2026). Nothing else was created by this project.

## Open items

- Workflows need the branch merged into `main` and four repository secrets
  (see `AUTOMATION_SETUP.md`). The daily append has only been run read-only.
- CAMS `available_at` is an estimate (hour + 24 h); publication is unverified.
- The other six proposed feature groups are not created.
- AQICN data must not be uploaded without the provider's permission.
- Compute use is not observable: the used-quota counter still reads 0.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
