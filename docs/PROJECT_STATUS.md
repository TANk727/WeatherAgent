# Project status

Updated 26 December 2026. Submission deadline: 5 January 2027.

| Phase | State |
|---|---|
| 1. Data sources and foundation | Done |
| 2A. Historical backfill, forecast gap | Done |
| 2B. Validation and EDA | Done |
| 3A. Hopsworks connection and schemas | Done |
| 3B. Hopsworks write verification | Done |
| 3C. Full historical ingestion | Done |
| 3D. Automated ingestion | Running on GitHub, with an hourly guard; scheduled runs are often late or skipped |
| 4A. Feature engineering | Done, committed locally (`FEATURE_ENGINEERING.md`) |
| 4B. Engineered features in Hopsworks | History uploaded and verified; committed locally, not pushed |
| 5A. Seasonal naive and persistence baselines | Done locally (`BASELINES.md`); feature subsets selected |
| 5B. Random Forest | Trained and validated locally (`RANDOM_FOREST.md`); not committed or registered |
| Other models, agents, dashboard | Not started |

## Remote resources

Five offline Hudi feature groups, version 1, each with an SDK-created
materialization job. Reference groups:

| Group | Rows | UTC range | Table size |
|---|---|---|---|
| `weather_reference_hourly` (ERA5) | 25,992 | 2024-01-01 00:00 to 2026-12-18 23:00 | 2.2 MB |
| `air_quality_reference_hourly` (CAMS) | 26,112 | 2024-01-01 00:00 to 2026-12-23 23:00 | 1.3 MB |

`live_modelled_conditions` holds current modelled readings (9 test rows from
local runs and workflow runs; 29 rows on 26 December 2026). Nothing else was created by this project.

## Open items

- Phase 4B onwards is not pushed, so GitHub does not yet upload features. Daily
  batching and bounded job retries are written and tested offline only.
- A Hudi job failure on `live_modelled_conditions` (26 December) succeeded on
  rerun; watch for it.
- External hourly trigger (`CRON_JOB_SETUP.md`) is not configured.
- Retrying only missing providers has been tested offline only.
- Features use forecasts and delayed CAMS; no observed weather history.
- CAMS `available_at` is an estimate (hour + 24 h); publication is unverified.
- Station, forecast input, ledger, agent and drift groups are not created.
- AQICN data must not be uploaded without the provider's permission.
- Compute use is not observable: the used-quota counter still reads 0.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
