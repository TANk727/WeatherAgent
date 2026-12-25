# Feature engineering (Phase 4A)

Local only: nothing is uploaded and no model is trained. Built 26 December 2026
(Karachi time). Rules come from `DATA_CONTRACT.md`.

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
