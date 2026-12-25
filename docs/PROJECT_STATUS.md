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
| Feature engineering, model training, agents, dashboard | Not started |

## Remote resources

Two offline Hudi feature groups, version 1, each with an SDK-created
materialization job:

| Group | Rows | UTC range | Table size |
|---|---|---|---|
| `weather_reference_hourly` (ERA5) | 25,992 | 2024-01-01 00:00 to 2026-12-18 23:00 | 2.2 MB |
| `air_quality_reference_hourly` (CAMS) | 26,112 | 2024-01-01 00:00 to 2026-12-23 23:00 | 1.3 MB |

Nothing else was created by this project.

## Open items

- The history is a snapshot; no scheduled updates exist yet.
- CAMS `available_at` is an estimate (hour + 24 h); publication is unverified.
- The other seven proposed feature groups are not created.
- AQICN data must not be uploaded without the provider's permission.
- Compute use is not observable: the used-quota counter still reads 0.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
