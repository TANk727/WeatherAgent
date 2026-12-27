# Feature engineering (Phases 4A and 4B)

No model is trained. Built 26 December 2026 (Karachi time). Rules come from `DATA_CONTRACT.md`.

```powershell
python scripts/build_features.py
```

```powershell
python scripts/build_features.py --live
```

```powershell
python scripts/build_features.py --check-parity 2026-12-17T00
```

Run inside `.venv` (pandas, numpy, pyarrow; already pinned).

## Code

| File | Does |
|---|---|
| `src/forecasting/features.py` | all features; used by training and inference |
| `src/forecasting/dataset.py` | history loader, targets, splits and eligibility |
| `src/forecasting/live_inputs.py` | live loader (Open-Meteo Previous Runs and Air Quality) |

## Availability at issue time T

| Input | Treated as published | Used as |
|---|---|---|
| `gfs_seamless` `previous_day1/2` | run cycle + 7 h | forecast for T+h; day-1 series up to T for history features |
| CAMS AQI, UV, pollutants | hour + 24 h (estimate) | history ending at T - 24 h |
| ERA5 | hour + 6 days | **labels only** |
| Calendar (Karachi time) | always | cyclical hour and day of year |

- `wx_*` lags count back from **T**. They are day-1 **forecasts** of past hours,
  not observations: ERA5 has no live equivalent, and the project has no live
  weather history long enough.
- `aq24_*` lags count back from **T - 24 h**, so `aq24_us_aqi_lag_1h` is 25 h old.
- Past CAMS UV is never used as a forecast of T+h.

## Features (462)

| Group | Count | Content |
|---|---|---|
| Issue calendar | 4 | hour and day of year, sine and cosine |
| `wx_*`, `aq24_*` | 442 | lag 0, 1, 3, 6, 12, 24, 48, 168 h; change per hour over 1, 3, 6, 24 h; rolling mean, std, min, max over 3-168 h; rain totals; missing flags and coverage |
| Horizon | 16 | horizon, T+h forecast (wind as u and v), lead day, temperature change, rain totals to T+h, missing flag, target calendar |

Rolling statistics need half their window; rain totals need all of it. Missing
values stay empty (nothing is filled), with flags. Any imputation must be fitted
inside each training fold.

Some flags, coverage columns and 24-168 h UV minima are constant after the
warm-up. Drop constant columns inside the training fold.

## Targets

One row per (T, h), h = 1-24: temperature, humidity, precipitation, rain
occurrence (0.1 mm or more), wind speed, wind direction (degrees, u, v), US AQI,
UV index. Weather labels are ERA5, AQI and UV are CAMS: modelled references, not
measurements. Direction is unreliable below 1.5 m/s; mask it when scoring.

## Outputs (`data/processed/features/`, ignored by Git)

| File | Rows x columns |
|---|---|
| `issue_features.parquet` | 25,968 x 446 |
| `horizon_features.parquet` | 623,232 x 18 |
| `targets.parquet` | 623,232 x 14 |
| `report.json` | feature names, splits, eligibility per fold |

History stops 24 h before the forecast archive ends, so every row has its full
horizon.

Join the first two with `features.model_table` (materialise per horizon or fold:
the full join is large).

## Splits and eligibility

`training_mask(targets, name, cutoff)` keeps rows issued from 22 January 2024
whose label hour is 72 h before the cutoff **and** whose label was readable by
it (6 days for ERA5). Folds are the four quarters of 2025. 2026 is the
retrospective test: already inspected, no model or feature selection on it.

| Final fit before 2026 | (T, h) rows | about issue hours |
|---|---|---|
| Six weather targets (8 columns) | 405,228 | 16,885 |
| US AQI, UV | 406,932 | 16,956 |

Rows from neighbouring hours and horizons overlap heavily, so the independent
information is far less than the row count. Rain occurs in about 5% of rows.

## Checks

`tests/test_features.py` (synthetic data): values, target alignment, the lead
rule against `splits.py`, changing anything published after T leaves features
unchanged, labels after the cutoff are excluded, one-hour and batch builds
agree, and both loaders agree.

On real data: features for 2026-12-17 00:00 UTC from the live APIs equalled
those from the stored history (11,088 of 11,088 values).

## Limitations

- CAMS publication time is unverified, and archived values may differ from what
  was served at the time. The parity check compares two later downloads, so it
  cannot detect this.
- The 7 h forecast delay is from one reading of provider metadata.
- Only `gfs_seamless` is built. `best_match` and `ecmwf_ifs025` delays are
  unmeasured; comparing them needs an approved assumption.
- Live OpenWeather and AQICN readings have no history and are not features.

## Hopsworks (Phase 4B)

```powershell
python scripts/ingest_features.py --write
```

```powershell
python scripts/ingest_features.py --verify
```

| Group (version 1, offline, Hudi) | Primary key (plus `event_time`) | Columns | Size on 26 Dec |
|---|---|---|---|
| `engineered_issue_features` | city, feature_set | 454 (446 features) | 59.1 MB |
| `engineered_horizon_features` | city, feature_set, horizon_h | 25 (16 features, `horizon_h` among them) | 34.9 MB |

`event_time` is the issue time T and `available_at` equals T, always flagged as
estimated. Join on city, feature_set and event_time. `feature_set` is
`gfs_seamless_v1`; change it if a feature changes meaning. **Targets are not
stored**: rebuild them with `dataset.add_targets` from the reference data. These
two groups replace the planned single `engineered_features` JSON group.

History: T from 2024-01-01 00:00 to 2026-12-17 23:00, then caught up from live
APIs. A stored key is never rewritten, so later provider revisions are not
applied. Catch-up rows use values as served when built (`ingested_at`).

### Daily batch upload

`scripts/ingest_live.py` calls `engineered.update` after storing live rows, and
also when the hour is already ingested. Raw ingestion stays hourly. Features are
uploaded only when **24 or more hours** are missing, in one batch holding every
hourly issue time and all 24 horizons (one commit and one job per table a day
instead of 24). The batch looks back 168 hours, so skipped or failed runs heal.
Both groups are attempted even if one fails; reads are retried; every usable hour
must then hold its issue row and all 24 horizons. Otherwise the run fails (raw
readings are already stored). On 26 December (UTC) the first daily upload stored
issue rows but no horizon rows and still passed; 576 rows were added by hand with
`ingest_features.py --update` and verified (26,182 hours, 628,368 horizon rows,
no gaps or duplicates).

Nothing is kept on the runner between runs. Each hour is **rebuilt** from the
Open-Meteo Previous Runs and Air Quality archives, using only what was published
by that hour's issue time. Stored features lag by up to about a day; inference
must build its own features (`build_features.py --live`).

**Limitation.** Reconstruction depends on the provider archive. On 26 December,
597 issue hours and their 14,328 horizon rows (481,182 values) rebuilt bit for
bit from the live APIs, but the compared downloads were at most about a day
apart, and Open-Meteo does not promise that archived values never change.
Stored rows are never rewritten, and `ingested_at` records when each was built.

Manual catch-up (uploads at once):
`ingest_features.py --update --since 2026-12-18T00`. The daily batch is deployed
on GitHub (pushed 26 December).

### Quotas

The issue group grew from 39.9 to 59.1 MB after one hourly row, probably because
Hudi keeps older file versions; the long-run size has not been observed.

Storage and feature store quotas read as unset (-1), compute as 60,000,000 s with
the used counter at 0. Free-tier limits are not published, so fit is inferred
from these and the small size; the account has no payment method.

### Seen during this work

- Reading all horizon rows in one query exceeded the query service deadline;
  reads are now split into 60-day windows.
- One `live_modelled_conditions` materialization job failed inside Hudi's
  metadata table (`ArrayIndexOutOfBoundsException`). One rerun of the job stored
  the queued rows. The cause is unknown and it may recur.

## Storage growth (read-only investigation, 26 December 2026)

Both engineered tables are Hudi copy-on-write. Each commit rewrites the data file
it touches and keeps the earlier version:

| Table | Data files | Rewritten per hourly insert |
|---|---|---|
| issue | 5 Parquet, 58.6 MB (one file id, three ~19 MB versions) | about 19 MB |
| horizon | 10 Parquet, 34.5 MB | about 4.8 MB |

Timeline and metadata files are under 1 MB per table. Old versions should be
removed by Hudi's cleaner; its retention here was **not** read (the properties
file could not be downloaded), so the steady size is unknown. Without cleaning,
hourly inserts would add about 575 MB a day.

**Done:** uploads are now daily (above). If growth still matters, version 2
groups partitioned by month would limit each rewrite to one month; that needs a
re-upload and approval.

## Transient Hudi job failures

Seen once: a materialization job failed inside Hudi's metadata table and one
rerun stored the queued rows. `src/feature_store/jobs.py` now handles this for
live, engineered and daily history-refresh writes:

- A failed job after an insert is rerun, never re-inserted: at most 2 reruns,
  after 60 and 180 s, only once no execution is running. No rerun if every key
  is already stored. The caller then reads back and compares.
- Each step is logged without SDK error text. If reruns are exhausted the run
  fails, for feature uploads too.
- Workflow limits are 30 minutes (live) and 45 (daily refresh). Jobs took about
  1.5-2.5 minutes on 26 December.
- The manual history uploads are not covered.
- Before reading, a job left failed by an earlier run is rerun, so its queued
  rows are not sent a second time.
- If it still fails, the write fails. For live rows that hour is not stored until
  the job is fixed, so read the Hopsworks job log.

It met its first real failure on 27 December 2026 (live run, 01:17 UTC) and
wrongly reported a recovery: it took the highest execution id as the latest job,
but ids are not in time order. It now uses the submission time, and a successful
job counts as a recovery only if the sent rows are stored. The corrected version
is tested offline only.
