# Project status

Updated 27 December 2026. Submission deadline: 5 January 2027.

## RESUME HERE

**Next:** the agents run hourly; the first real run succeeded on 27 December at
15:21 UTC (`AGENTS.md`, "Hourly run"). They create the `forecast_scores` group when
the first labels arrive. LLM wording is on (`AGENT_LLM`); the
alerts pass, but the first two reports were rejected over one word. That rule is
gone; check that the next report passes. Drift-started training has never run; keep `DRIFT_TRAINING` unset until a
few LLM runs have gone well. Then, from
`REQUIREMENTS.md`: report. SHAP (`EXPLANATIONS.md`) and
the dashboard (`DASHBOARD.md`) are on `main`; the dashboard is live at
<https://10pearlsweatheragent.streamlit.app/>, updated after each hourly
run (`DASHBOARD_PUBLISH`). Earliest live comparison: AQI
and UV 5 January 2027, weather 10 January (PKT).

**First cloud training** (27 December, 10:45-11:10 UTC): succeeded in 25 minutes,
24 of them training. The registry is unchanged (promotion off). Its scores are in
the run's `training-report` file, which needs a GitHub sign-in to download and
has not been read yet.

**Done:** phases 1 to 6B. The champion bundle `20261226T1900Z` (no holdout
score) and, separately, the SARIMAX challengers are version 1 in the Model
Registry (`MODEL_REGISTRY.md`).

**Champions** (frozen; 2026 pooled, `RETROSPECTIVE_EVALUATION.md`):

| Target | Model | Score |
|---|---|---|
| Temperature | Random Forest | MAE 0.82 C |
| Humidity | LSTM | MAE 5.46% |
| Wind speed, direction | LSTM | MAE 0.71 m/s, 12.1 deg |
| US AQI | LSTM | MAE 10.2 |
| UV index | Random Forest | MAE 0.199 |
| Rain probability | Random Forest | Brier 0.034; almost no hour reaches 0.5 |
| Rainfall amount | LSTM | Failed: no better than all zeros |

Do not tune on 2026 or change the frozen files. Rainfall outputs are
experimental and unsuitable for warnings.

**Deployment:** the agents (`AGENTS.md`) were pushed 27 December. Live runs on
the earlier `36c8515` succeeded (26 December 23:17 and 27 December 00:17 UTC).

**Pending verification** (as of 27 December 14:00 UTC):

- Checked 27 December 00:45 UTC (read only): engineered features to 26
  December 21:00, no gaps in the last four days, 24 horizons each, last jobs
  succeeded; ERA5 to 20 December, CAMS to 24.
- `forecast_ledger` (version 1, offline) holds 192 forecasts issued 27
  December 02:00 UTC, uploaded by hand and verified. No schedule adds more.
- The Groq wording and drift-started training have never run for real.
- The frozen-file check hashes exact bytes: a fresh Windows checkout would
  probably fail it through line-ending conversion.

The job retry fix worked on its first real case: the readings lost at 01:17 UTC
were stored by the 02:17 run, with no duplicates. `tests.yml` runs the whole
offline suite on every push.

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
| 5B. Random Forest | Trained and validated locally (`RANDOM_FOREST.md`); registered only if champion |
| 5C. SARIMAX | Trained and validated locally (`SARIMAX.md`); registered as challengers |
| 5D. LSTM | Trained and validated locally (`LSTM.md`); registered only if champion |
| 5E. Model comparison | Done on 2025 folds (`MODEL_COMPARISON.md`) |
| 5F. 2026 retrospective evaluation | Done (`RETROSPECTIVE_EVALUATION.md`) |
| 6A. Champion refit and local inference | Done locally (`INFERENCE.md`) |
| 6B. Hopsworks Model Registry | Done and verified (`MODEL_REGISTRY.md`) |
| 6C. Daily training and promotion | Built, dry run only; not pushed, promotion off (`TRAINING.md`) |
| 7. Agents: forecast, alerts, report, drift | Built and pushed (`AGENTS.md`) |
| Scheduled inference | Workflow written, disabled |
| Dashboard | Live, needs no key (`DASHBOARD.md`) |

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
- Station, forecast input, agent and drift groups are not created.
- Agent state is a local file; a cloud runner would lose alert and report state.
- AQICN data must not be uploaded without the provider's permission.
- Compute use is not observable: the used-quota counter still reads 0.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
