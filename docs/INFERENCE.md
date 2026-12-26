# Production champions and local inference (Phase 6A)

Runs locally; nothing is scheduled. The bundle is also in the Model Registry
(`MODEL_REGISTRY.md`).

    python scripts/refit_champions.py --fetch   # snapshot history, then refit
    python scripts/forecast_now.py              # forecast the current hour

## Refit

Champions and settings are those frozen in `evaluation_freeze.json`: forest
parameters and feature subsets, and each LSTM's selected epoch count. No search
or cross-validation. A label is used only if it was readable at the cutoff
(ERA5 6 days, CAMS 24 h) and is at least 72 h before it. LSTM scaling is fitted
on those rows.

First bundle, `20261226T1900Z` (cutoff 26 December 2026 19:00 UTC):

| Model | Family | Last label (UTC) | Size |
|---|---|---|---|
| temperature | Random Forest | 20 Dec 19:00 | 5.6 MB |
| rain probability | Random Forest | 20 Dec 19:00 | 1.6 MB |
| UV index | Random Forest | 23 Dec 18:00 | 4.3 MB |
| humidity, rainfall, wind speed, wind u, wind v | LSTM | 20 Dec 19:00 | 38 KB each |
| US AQI | LSTM | 23 Dec 18:00 | 37 KB |

The refit took 394 s (peak 707 MB). Data came from the approved Open-Meteo
endpoints with three requests; overlapping values matched the evaluation data.

**These models have no holdout score.** The 2025 and 2026 figures belong to the
frozen models, which are unchanged.

## Files

- Snapshot: `data/processed/production/` (ignored by Git).
- Bundle: `models/production/<version>/` with `manifest.json` (hashes, cutoffs,
  rows, features, library versions); `models/production/LATEST` names it.

## `src/forecasting/inference.py`

`Bundle.load(folder)` checks every file's hash first. `forecast(weather, air,
issue_time)` returns 24 horizons of temperature, humidity, rainfall amount and
probability, wind speed and direction, US AQI and UV, each with a status:

| Status | Meaning |
|---|---|
| `ok` | inputs complete |
| `experimental` | rainfall; unsuitable for warnings |
| `degraded` | the other input source is incomplete |
| `clipped` | outside physical limits, held at the limit |
| `uncertain_low_wind` | direction below the calm threshold |
| `unavailable` | required inputs missing; no value |

- A target hour without a published GFS forecast is unavailable, never filled.
- A source is incomplete if the issue hour is missing or more than 10% of the
  48 sequence hours are.
- Impossible input values are ignored and reported.
- Issue times must be whole, timezone-aware hours that are not in the future;
  results 2 h old or more are marked stale.
- The result carries the bundle version, model hashes, last labels and inputs.

Rainfall is millimetres in the hour ending at the target time (ERA5); wet means
0.1 mm or more. ERA5 can miss local extremes (2 April 2026: 6.6 mm against
38.7 mm reported in the city, `EDA_REPORT.md`).

## First live run, 26 December 2026 19:00 UTC

All values available. Forecasts from two processes were identical, and match the
training prediction path. GFS itself showed an unusually cool, dry night and
day; the humidity model gave about 30% where GFS said 8%. Nothing can confirm
either yet.

## Not done

Scheduled inference and monitoring. SARIMAX is not in the bundle; it is
registered separately as a challenger.
