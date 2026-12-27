# Daily training and promotion (Phase 6C)

Built and pushed 27 December 2026 (Karachi). Promotion is off.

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
dispatch (a dry run unless `dry_run` is unticked), or on `repository_dispatch` `drift-detected` or a start by the Drift
Agent, if `DRIFT_TRAINING` is on (`AGENTS.md`). Random Forest and LSTM daily; SARIMAX on Sundays. SARIMAX is never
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

The rule is `config/promotion_rule.json`, adopted 26 December 22:00 UTC, before
any live score existed: 6-day window, 4 of 6 daily wins, 2% improvement. A window
that starts before adoption is never scored.

- V_start is the challengers' training cutoff; the window is the issue days from
  V_start, all 24 horizons, every label readable.
- V_start must be at least 24 h after the champion's training cutoff, so neither
  model was fitted with any validation label. Otherwise no score is computed.
- All models are scored on the same rows; 90% of the window must be scorable.
- Error is MAE; Brier for rain probability; angular error for direction, calm
  hours excluded.
- Rain targets also need 24 wet hours and must beat forecasting no rain. Their
  outputs stay experimental.
- The better of Random Forest and LSTM is taken, which favours the challenger
  slightly.
- Frozen 2026 results are never read.

Every run also reports MAE, RMSE and R2 per target for each trained family and
for the naive baseline (the value 24 hours before the target hour), on the rows
all of them cover. The challengers were fitted before those rows, so this needs
no champion and works while a comparison is not yet allowed. It never promotes.
The naive value is published days later for ERA5, so it is a yardstick only.

## Earliest possible comparison (Pakistan time, UTC+5)

Champion cutoff: 27 December 00:00 PKT, all targets. Window: issue hours from
28 December 05:00 to 3 January 05:00; last label 4 January 04:00.

| Targets | Label delay | Labels readable | First history refresh with them |
|---|---|---|---|
| US AQI, UV | 24 h | 5 January 04:00 | 5 January 08:43 |
| Temperature, humidity, rainfall, rain probability, wind speed, wind direction | 6 days | 10 January 04:00 | 10 January 08:43 |

The refresh is scheduled at 08:43 PKT but has started as late as 15:35, and
training follows it and takes about an hour. A late provider moves the date.
AQI and UV can first be compared **on the deadline day**, only if the workflow is
pushed and runs; weather targets cannot be before it.

## Historical replay (2025)

    python scripts/replay_promotion.py      # local, writes data/processed/replay/

59 consecutive 6-day windows per target, on predictions the 2025 fold models
made for rows they had not seen. Each target was run twice, starting from Random
Forest and from LSTM. "Held" means the promoted model was still better in the
following window.

| Target | Promotions | Held | Error following the rule vs never promoting: from RF | from LSTM |
|---|---|---|---|---|
| Temperature | 37 | 25/37 | 1.028 vs 1.033 | 1.030 vs 1.048 |
| Humidity | 35 | 17/33 | 6.127 vs 6.323 | 6.091 vs 6.029 |
| Rainfall amount | 1 | 1/1 | 0.0411 vs 0.0404 | 0.0309 vs 0.0309 |
| Rain probability (Brier) | 1 | 1/1 | 0.0343 vs 0.0343 | 0.0354 vs 0.0376 |
| Wind speed | 31 | 13/29 | 0.738 vs 0.766 | 0.737 vs 0.742 |
| Wind direction | 29 | 18/29 | 16.15 vs 16.51 | 16.06 vs 16.05 |
| US AQI | 13 | 9/13 | 12.12 vs 14.60 | 12.00 vs 11.72 |
| UV index | 21 | 11/21 | 0.248 vs 0.238 | 0.249 vs 0.316 |

A promotion after the last window of a run has no following window to judge it.
Overall 95 of 164 judged promotions held (58%). Following the rule gave lower
error in 9 of 16 runs, higher in 5, the same in 2. It mostly rescues a weak
starting family and often hurts a strong one. For humidity, wind speed and UV a
win is close to a coin toss at the next window, so the replay does not support
switching promotion on for them.

Limits: it tests the rule, not the models. The families were chosen using these
folds, fold models are refitted quarterly rather than daily, and SARIMAX is not
promotable so it is not replayed. The first run found that calm hours counted
against wind direction coverage; that was fixed (no threshold changed).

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

## Inference

`forecast_now.py` uses `src/forecasting/champion.py`: the version the manifest
names (the committed pin before any promotion), else the last bundle verified on
this machine (`models/champion_cache/`), else `models/production` if it matches
the pin. Every file's hash is checked before anything is loaded. `--offline`
skips the registry.

## To activate

1. The first run on GitHub succeeded on 27 December (25 minutes). Read its
   `training-report` file (GitHub sign-in needed).
2. When wanted, set the repository variable `MODEL_PROMOTION` to `enabled`.
