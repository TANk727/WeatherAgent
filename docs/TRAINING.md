# Daily training and promotion (Phase 6C)

Built 27 December 2026 (Karachi). Not pushed; promotion is off.

    python scripts/daily_training.py                    # dry run, no remote write
    python scripts/daily_training.py --promote          # publish improved targets
    python scripts/daily_training.py --families random_forest lstm sarimax

## Inputs

Hopsworks only: the two engineered groups, the ERA5 and CAMS reference groups
and the Model Registry, plus the tracked `config/training_config.json` (forest
feature subsets and parameters in code, LSTM epochs, SARIMAX orders and starting
parameters). Nothing is searched. No local CSV or model file is read.

Stored hours are put on a full hourly grid; gaps stay empty and flagged. Labels
are rebuilt from the reference groups and kept only if readable now (ERA5 6 days,
CAMS 24 h).

## Schedule

`daily-training.yml` runs after a successful "Daily history refresh", on manual
dispatch, or on `repository_dispatch` `drift-detected` (no drift monitor exists
yet). Random Forest and LSTM daily; SARIMAX on Sundays. SARIMAX is never
promoted. One run at a time, 150 minute limit, report kept 30 days.

## Dry run (26 December 2026, this laptop, all three families)

| Step | Seconds |
|---|---|
| Champion download | 24 |
| Data retrieval (26,158 issue hours, 627,792 horizon rows) | 220 |
| Training and prediction, eight targets | 3,789 |
| Total | 4,033 (67 minutes) |

No target was eligible, nothing was written remotely. A run without SARIMAX was
not timed separately.

## Evaluation

- V_start is the challengers' training cutoff. The window is 7 issue days from
  V_start, all 24 horizons, every label readable.
- V_start must be at least 24 h after the champion's training cutoff, so neither
  model was fitted with any validation label. Otherwise no score is computed.
- All models are scored on the same rows; 90% of the window must be scorable.
- Promotion needs 2% lower error (MAE; Brier for rain probability; angular error
  for direction, calm hours excluded) and a better daily mean on 4 of 7 days.
- Rain targets also need 24 wet hours and must beat forecasting no rain. Their
  outputs stay experimental.
- The better of Random Forest and LSTM is taken. Choosing the best of two on the
  same window favours the challenger slightly.
- Frozen 2026 results are never read.

With the champion fitted 26 December 19:00 UTC, the first possible comparison is
about **6 January 2027 for AQI and UV** and **11 January for weather targets**.
Both are after the 5 January deadline, so no promotion can happen before it.

## Promotion and state

1. A new bundle is the champion's files with only the winning models replaced.
2. It is registered as the next `karachi_weather_champions` version, downloaded,
   checked against hashes and required to reproduce the evaluated forecasts.
3. Only then is the next `karachi_champion_manifest` version published, pointing
   to it. If another run moved the manifest, nothing is published.

No manifest exists yet: until the first promotion the champion is the version
pinned in `model_registry.json`. A failure at any step leaves the manifest, and
so the working champion, unchanged; an unreferenced bundle version may remain.
Rollback is publishing a manifest that names an earlier version (no command
yet). Downloaded manifests are checked for integrity, but the trust anchor after
the first promotion is the registry itself, and joblib files can run code.

`forecast_now.py` still reads the local bundle; it does not follow the manifest.

## To activate

1. Push (changes what GitHub runs). The workflow uses the existing
   `HOPSWORKS_API_KEY` and `HOPSWORKS_PROJECT` secrets.
2. Run it once by hand and read the report.
3. When wanted, set the repository variable `MODEL_PROMOTION` to `enabled`.
