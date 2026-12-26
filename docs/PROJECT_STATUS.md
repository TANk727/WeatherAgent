# Project status

Updated 27 December 2026. Submission deadline: 5 January 2027.

## RESUME HERE

**SARIMAX (Phase 5C) is trained and validated locally** (`SARIMAX.md`),
committed locally.

**LSTM (Phase 5D)** is trained and validated locally (`LSTM.md`),
committed locally.

**Model comparison (Phase 5E)** is committed (`MODEL_COMPARISON.md`).

**2026 retrospective evaluation (Phase 5F)** is committed
(`RETROSPECTIVE_EVALUATION.md`). Champions are frozen: Random Forest for
temperature, rain probability and UV; LSTM for the rest. Rainfall amount failed
(no better than all zeros). Do not tune on 2026.

**Phase 6A** (champion refit, local inference) is committed
(`INFERENCE.md`). Not yet: registry, scheduled inference, monitoring.
No next task is approved.

**Deployment:** `origin/main` = `f1d52fb` (26 December). Live ingestion
succeeded on it at 14:17 UTC. Live timeout 30 minutes, daily 45.

**Check first (not yet seen on the new code):**

- First daily feature upload, expected with the run around 21:17 UTC on
  26 December, once 24 hours are pending. If uploads stall, catch up before
  1 January (7-day lookback; `FEATURE_ENGINEERING.md`).
- Daily history refresh at 03:43 UTC.

**Blockers:** none.

| Phase | State |
|---|---|
| 1. Data sources and foundation | Done |
| 2A. Historical backfill, forecast gap | Done |
| 2B. Validation and EDA | Done |
| 3A. Hopsworks connection and schemas | Done |
| 3B. Hopsworks write verification | Done |
| 3C. Full historical ingestion | Done |
| 3D. Automated ingestion | Running, with an hourly guard; GitHub's own schedule is often late or skipped |
| 4A. Feature engineering | Done (`FEATURE_ENGINEERING.md`) |
| 4B. Engineered features in Hopsworks | History verified; daily batch upload deployed, first one pending |
| 5A. Seasonal naive and persistence baselines | Done (`BASELINES.md`); feature subsets selected |
| 5B. Random Forest | Trained and validated locally (`RANDOM_FOREST.md`); models not registered |
| 5C. SARIMAX | Trained and validated locally (`SARIMAX.md`); models not registered |
| 5D. LSTM | Trained and validated locally (`LSTM.md`); models not registered |
| 5E. Model comparison | Done on 2025 folds (`MODEL_COMPARISON.md`) |
| 5F. 2026 retrospective evaluation | Done (`RETROSPECTIVE_EVALUATION.md`) |
| 6A. Champion refit and local inference | Done locally (`INFERENCE.md`) |
| Other models, agents, dashboard | Not started |

## Remote resources

Offline Hudi feature groups, version 1, each with an SDK-created
materialization job. Reference groups:

| Group | Rows | UTC range | Table size |
|---|---|---|---|
| `weather_reference_hourly` (ERA5) | 25,992 | 2024-01-01 00:00 to 2026-12-18 23:00 | 2.2 MB |
| `air_quality_reference_hourly` (CAMS) | 26,112 | 2024-01-01 00:00 to 2026-12-23 23:00 | 1.3 MB |

`live_modelled_conditions` holds current modelled readings (9 test rows from
local runs and workflow runs; 29 rows on 26 December 2026).
`engineered_issue_features` and `engineered_horizon_features` hold features to
25 December 21:00 UTC.

## Open items

- `live_modelled_conditions` jobs have failed 3 of 27 times (Hudi metadata
  error). Reruns are automatic but have not met a real failure yet.
- Hourly `workflow_dispatch` runs at :17 show an external trigger is active;
  `CRON_JOB_SETUP.md` and `AUTOMATION_SETUP.md` may not say so.
- A manual run beside a scheduled one could overlap.
- Retrying only missing providers has been tested offline only.
- Features use forecasts and delayed CAMS; no observed weather history.
- CAMS `available_at` is an estimate (hour + 24 h); publication is unverified.
- Station, forecast input, ledger, agent and drift groups are not created.
- AQICN data must not be uploaded without the provider's permission.
- Compute use is not observable: the used-quota counter still reads 0.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
