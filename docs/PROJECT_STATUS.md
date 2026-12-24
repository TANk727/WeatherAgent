# Project status

Updated 25 December 2026. Submission deadline: 5 January 2027.

| Phase | State |
|---|---|
| 1. Data sources and foundation | Done |
| 2A. Historical backfill, forecast gap | Done |
| 2B. Validation and EDA | Done |
| 3A. Hopsworks connection and schemas | Done |
| 3B. Hopsworks write verification | Done |
| Full upload, model training, agents, dashboard | Not started |

## Remote resources

One feature group, `weather_reference_hourly` version 1 (offline, Hudi), holding
**24 test rows**: ERA5, 28 June 2025, 00:00-23:00 UTC. SDK-created
materialization job: `weather_reference_hourly_1_offline_fg_materialization`.
Nothing else was created by this project.

## Open items

- Full historical upload needs approval.
- The other proposed feature groups are not created.
- Hopsworks storage and compute limits are not published; check the web UI.
- CAMS publication timing is unverified.
- AQICN data must not be uploaded without the provider's permission.
- Delays for `best_match` and `ecmwf_ifs025` forecasts are unmeasured.
