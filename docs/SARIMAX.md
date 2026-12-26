# SARIMAX (Phase 5C)

Trained 26 December 2026 with `statsmodels` 0.15.0. Local only.

    python scripts/train_sarimax.py     # resumes from checkpoints

Needs the output of `build_features.py` and `train_forest.py`.

## Design

- One hourly series per target. Regression on the GFS forecast and calendar
  harmonics, with seasonal ARMA errors, no differencing
  (`src/forecasting/sarimax.py`).
- One filter pass serves every issue time. No refitting per prediction hour.
- The newest observation is issue time minus the label delay (ERA5 144 h,
  CAMS 24 h), so the forecast for T+h is delay + h steps ahead.
- History uses `previous_day1` GFS values; target hours use the run available
  at the issue time.
- Wind direction comes from separate u and v models.
- Rain is yes/no from the precipitation amount (0.1 mm or more). No probability
  is produced, so there is no Brier score.

## Selection and training

Candidates: (2,0,0), (2,0,1), (2,0,0)x(1,0,0,24), (1,0,1)x(1,0,1,24). The
lowest MAE on October to December 2024 wins, per target. Then one fit per 2025
quarter and a final fit before 2026. 2026 was not used.

(1,0,1)x(1,0,1,24) was chosen for every target except precipitation, (2,0,1),
where all four candidates were within 0.0003 mm.

Every fold and final fit converged; one UV fold needed a restart. Three
selection candidates also needed a restart. The (1,0,0) fallback was never used.

The run took 99 minutes in two single-threaded processes (temperature's four
selection fits were done earlier, about 5 minutes). Peak memory was 742 MB per
process. Each model is 1.1 to 1.5 KB of JSON in `models/sarimax/`. Reloaded
models reproduced their predictions exactly.

## +24 h results, 2025 folds pooled

MAE on identical rows (8,664; 8,225 for direction).

| Metric | SARIMAX | Random Forest | Persistence | GFS | Seasonal naive* |
|---|---|---|---|---|---|
| Temperature (C) | 1.17 | 1.08 | 1.49 | 1.55 | 0.844 |
| Humidity (%) | 9.0 | 6.7 | 11.5 | 14.1 | 7.225 |
| Precipitation (mm) | 0.045 | 0.047 | 0.050 | 0.031 | 0.041 |
| Wind speed (m/s) | 1.18 | 0.83 | 1.71 | 1.53 | 1.158 |
| Wind direction (deg) | 30.6 | 18.1 | 43.3 | 21.3 | 26.0 |
| US AQI | 13.8 | 15.2 | 15.9 | - | 11.513 |
| UV index | 0.235 | 0.240 | 0.236 | - | 0.190 |

\* Offline diagnostic only: not published at the issue time, never a candidate.

Rain at +24 h, F1: SARIMAX 0.03, Random Forest 0.19, persistence 0.13,
GFS 0.18.

All horizons and folds: `data/processed/sarimax/metrics.csv`.

**Correction (27 December 2026):** this report first ranked SARIMAX against
seasonal naive as if it could run live. It cannot: its input is not published at
the issue time. It is shown for the assignment's comparison only.

Order selection was also rechecked without labels unpublished at the 2025 Q1
cutoff; every order is unchanged.

## Reading the results

- At +24 h SARIMAX beats persistence on every MAE above; on UV only by 0.001.
- It beats GFS on temperature, humidity and wind speed, not on precipitation or
  wind direction.
- It beats Random Forest on US AQI, and narrowly on UV and precipitation.
- It is not a replacement for Random Forest on weather variables.
- These scores assume history up to the newest publishable hour. See
  `MODEL_COMPARISON.md` for what a live forecast has today.

## Limitations

- Weather forecasts are at least 145 steps ahead, so they rest mainly on the
  GFS regression; the ARMA error state has little left to add.
- A linear model with Gaussian errors suits precipitation poorly (mostly zero,
  occasionally large).
- An hour with missing exogenous values is treated as unobserved; a target hour
  without them gets no forecast.
- CAMS delay is an estimate.

## Reloading a model

A model file holds parameters, order, exogenous column names and scaling, not
the filter state. To forecast it also needs:

- the target's hourly history from 22 January 2024 to the newest published
  value (`era5_weather_hourly.csv` or `cams_air_quality_hourly.csv`);
- `previous_day1` GFS values for the same hours;
- the GFS values available at the issue time for each target hour.

Checked on 26 December 2026 in fresh processes: input hashes matched the model
metadata, the stored Q4 forecasts were reproduced exactly, and the eight final
models gave identical forecasts in two processes.
