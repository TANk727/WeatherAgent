# Random Forest (Phase 5B)

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-train.txt -c constraints.txt
```

```powershell
.\.venv\Scripts\python.exe scripts/train_forest.py --max-samples 100000
```

`--final-only` refits the saved models without repeating the folds. Run
`run_baselines.py` first (feature lists). CPU only; the workflows do not install
scikit-learn.

## Setup

- One forest per target with `horizon_h` as a feature, 40 features each.
  Wind direction comes from separate u and v regressors. Rain occurrence is a
  classifier; its probability gives the Brier score, and yes means 0.5 or more.
- 50 trees, depth 12, leaf 5, 2 threads, seed 42, **100,000 rows drawn per tree**.
- The cap was added for time. On 2025 Q4 temperature it also scored better than
  all rows (MAE 1.232 against 1.328 °C; 67 s against 150 s). It was checked on
  that one target and fold only, and those are validation data.
- Missing values go to the trees as NaN, so no preprocessing is fitted.
- Training rows had their label readable before the fold started. Feature lists
  were chosen on pre-2025 rows.
- Every model and baseline is scored on the same rows. The run checks that
  persistence and the GFS forecast were published by each issue time.
  `seasonal_naive` was not (offline diagnostic only). 2026 is not used.
- Prediction uses one thread: with two, the last digits varied between runs.
  Saved models reload to identical predictions.

## +24 h, 2025 folds pooled

| Metric | Model | MAE | RMSE | R² |
|---|---|---|---|---|
| temperature_c | random_forest | 1.077 | 1.438 | 0.931 |
| temperature_c | persistence | 1.491 | 2.036 | 0.861 |
| temperature_c | gfs_forecast | 1.554 | 2.211 | 0.836 |
| temperature_c | seasonal_naive | 0.844 | 1.207 | 0.951 |
| relative_humidity_pct | random_forest | 6.683 | 9.144 | 0.825 |
| relative_humidity_pct | persistence | 11.545 | 16.356 | 0.441 |
| relative_humidity_pct | gfs_forecast | 14.130 | 17.819 | 0.337 |
| relative_humidity_pct | seasonal_naive | 7.225 | 11.281 | 0.734 |
| precipitation_mm | random_forest | 0.047 | 0.326 | -0.225 |
| precipitation_mm | persistence | 0.050 | 0.417 | -0.999 |
| precipitation_mm | gfs_forecast | 0.031 | 0.346 | -0.380 |
| precipitation_mm | seasonal_naive | 0.041 | 0.376 | -0.626 |
| wind_speed_ms | random_forest | 0.830 | 1.111 | 0.664 |
| wind_speed_ms | persistence | 1.708 | 2.214 | -0.335 |
| wind_speed_ms | gfs_forecast | 1.530 | 1.864 | 0.054 |
| wind_speed_ms | seasonal_naive | 1.158 | 1.545 | 0.350 |
| wind_direction_deg | random_forest | 18.129 | 30.696 | - |
| wind_direction_deg | persistence | 43.289 | 63.610 | - |
| wind_direction_deg | gfs_forecast | 21.294 | 34.546 | - |
| wind_direction_deg | seasonal_naive | 25.967 | 43.685 | - |
| us_aqi | random_forest | 15.190 | 20.672 | 0.189 |
| us_aqi | persistence | 15.920 | 22.288 | 0.057 |
| us_aqi | seasonal_naive | 11.513 | 16.918 | 0.457 |
| uv_index | random_forest | 0.240 | 0.591 | 0.946 |
| uv_index | persistence | 0.236 | 0.660 | 0.932 |
| uv_index | seasonal_naive | 0.190 | 0.556 | 0.952 |

| Rain model | Precision | Recall | F1 | Brier |
|---|---|---|---|---|
| random_forest | 0.603 | 0.116 | 0.194 | 0.036 |
| persistence | 0.131 | 0.128 | 0.129 | 0.081 |
| gfs_forecast | 0.405 | 0.116 | 0.180 | 0.049 |
| seasonal_naive | 0.394 | 0.392 | 0.393 | 0.057 |

## All horizons pooled

| Metric | Model | MAE | RMSE | R² |
|---|---|---|---|---|
| temperature_c | random_forest | 1.042 | 1.394 | 0.935 |
| temperature_c | persistence | 3.925 | 5.224 | 0.084 |
| temperature_c | gfs_forecast | 1.519 | 2.160 | 0.843 |
| temperature_c | seasonal_naive | 0.844 | 1.207 | 0.951 |
| relative_humidity_pct | random_forest | 6.376 | 8.661 | 0.843 |
| relative_humidity_pct | persistence | 19.636 | 25.943 | -0.408 |
| relative_humidity_pct | gfs_forecast | 14.250 | 17.779 | 0.339 |
| relative_humidity_pct | seasonal_naive | 7.227 | 11.272 | 0.734 |
| precipitation_mm | random_forest | 0.041 | 0.302 | -0.056 |
| precipitation_mm | persistence | 0.050 | 0.416 | -0.998 |
| precipitation_mm | gfs_forecast | 0.031 | 0.372 | -0.597 |
| precipitation_mm | seasonal_naive | 0.041 | 0.376 | -0.638 |
| wind_speed_ms | random_forest | 0.770 | 1.016 | 0.719 |
| wind_speed_ms | persistence | 1.868 | 2.395 | -0.564 |
| wind_speed_ms | gfs_forecast | 1.411 | 1.700 | 0.212 |
| wind_speed_ms | seasonal_naive | 1.155 | 1.541 | 0.352 |
| wind_direction_deg | random_forest | 16.923 | 28.935 | - |
| wind_direction_deg | persistence | 50.324 | 69.874 | - |
| wind_direction_deg | gfs_forecast | 19.706 | 32.200 | - |
| wind_direction_deg | seasonal_naive | 25.891 | 43.590 | - |
| us_aqi | random_forest | 14.743 | 20.152 | 0.228 |
| us_aqi | persistence | 14.756 | 21.066 | 0.156 |
| us_aqi | seasonal_naive | 11.524 | 16.917 | 0.456 |
| uv_index | random_forest | 0.240 | 0.594 | 0.945 |
| uv_index | persistence | 2.322 | 3.520 | -0.931 |
| uv_index | seasonal_naive | 0.189 | 0.556 | 0.952 |

| Rain model | Precision | Recall | F1 | Brier |
|---|---|---|---|---|
| random_forest | 0.674 | 0.123 | 0.208 | 0.034 |
| persistence | 0.118 | 0.116 | 0.117 | 0.082 |
| gfs_forecast | 0.585 | 0.153 | 0.243 | 0.045 |
| seasonal_naive | 0.393 | 0.389 | 0.391 | 0.057 |

## Every horizon

Random Forest MAE (Brier for rain), with the change against the better
operational baseline; positive is better.

| h | Temp | Humidity | Rain mm | Wind | Direction | AQI | UV | Rain Brier |
|---|---|---|---|---|---|---|---|---|
| 1 | 1.03 (+32%) | 6.23 (+48%) | 0.036 (-17%) | 0.74 (+46%) | 16.47 (+15%) | 13.95 (-17%) | 0.24 (+62%) | 0.034 (+23%) |
| 2 | 1.03 (+32%) | 6.23 (+53%) | 0.036 (-18%) | 0.74 (+46%) | 16.50 (+15%) | 14.06 (-13%) | 0.24 (+79%) | 0.034 (+23%) |
| 3 | 1.03 (+32%) | 6.23 (+56%) | 0.036 (-19%) | 0.75 (+46%) | 16.51 (+15%) | 14.16 (-9%) | 0.24 (+85%) | 0.034 (+23%) |
| 4 | 1.04 (+31%) | 6.24 (+56%) | 0.037 (-20%) | 0.75 (+46%) | 16.54 (+15%) | 14.26 (-7%) | 0.24 (+88%) | 0.034 (+23%) |
| 5 | 1.04 (+31%) | 6.25 (+56%) | 0.038 (-22%) | 0.75 (+46%) | 16.60 (+14%) | 14.36 (-5%) | 0.24 (+90%) | 0.034 (+23%) |
| 6 | 1.04 (+31%) | 6.26 (+56%) | 0.038 (-24%) | 0.75 (+46%) | 16.65 (+14%) | 14.48 (-4%) | 0.24 (+91%) | 0.034 (+23%) |
| 7 | 1.04 (+31%) | 6.28 (+56%) | 0.039 (-26%) | 0.75 (+46%) | 16.67 (+14%) | 14.58 (-3%) | 0.24 (+92%) | 0.034 (+23%) |
| 8 | 1.04 (+31%) | 6.29 (+56%) | 0.039 (-28%) | 0.75 (+45%) | 16.66 (+14%) | 14.67 (-3%) | 0.24 (+92%) | 0.034 (+22%) |
| 9 | 1.04 (+31%) | 6.30 (+56%) | 0.040 (-31%) | 0.75 (+45%) | 16.66 (+14%) | 14.74 (-2%) | 0.24 (+92%) | 0.034 (+22%) |
| 10 | 1.04 (+31%) | 6.31 (+56%) | 0.041 (-32%) | 0.76 (+45%) | 16.66 (+14%) | 14.80 (-1%) | 0.24 (+92%) | 0.034 (+22%) |
| 11 | 1.04 (+31%) | 6.32 (+56%) | 0.041 (-33%) | 0.76 (+45%) | 16.68 (+14%) | 14.83 (-0%) | 0.24 (+92%) | 0.034 (+22%) |
| 12 | 1.04 (+31%) | 6.33 (+56%) | 0.041 (-34%) | 0.76 (+45%) | 16.68 (+14%) | 14.85 (+1%) | 0.24 (+92%) | 0.034 (+22%) |
| 13 | 1.04 (+31%) | 6.35 (+56%) | 0.041 (-35%) | 0.76 (+45%) | 16.69 (+14%) | 14.87 (+2%) | 0.24 (+92%) | 0.034 (+22%) |
| 14 | 1.04 (+31%) | 6.36 (+55%) | 0.042 (-36%) | 0.76 (+45%) | 16.71 (+13%) | 14.88 (+3%) | 0.24 (+92%) | 0.034 (+22%) |
| 15 | 1.03 (+31%) | 6.36 (+55%) | 0.042 (-37%) | 0.76 (+45%) | 16.72 (+13%) | 14.89 (+4%) | 0.24 (+92%) | 0.034 (+22%) |
| 16 | 1.03 (+32%) | 6.36 (+55%) | 0.043 (-39%) | 0.76 (+45%) | 16.73 (+13%) | 14.94 (+4%) | 0.24 (+92%) | 0.034 (+22%) |
| 17 | 1.03 (+32%) | 6.37 (+55%) | 0.043 (-40%) | 0.77 (+45%) | 16.72 (+13%) | 14.98 (+5%) | 0.24 (+92%) | 0.034 (+22%) |
| 18 | 1.04 (+32%) | 6.42 (+55%) | 0.043 (-51%) | 0.78 (+45%) | 16.93 (+14%) | 15.00 (+5%) | 0.24 (+91%) | 0.034 (+23%) |
| 19 | 1.05 (+31%) | 6.46 (+55%) | 0.044 (-48%) | 0.79 (+45%) | 17.19 (+14%) | 15.01 (+6%) | 0.24 (+90%) | 0.034 (+23%) |
| 20 | 1.05 (+31%) | 6.52 (+54%) | 0.045 (-47%) | 0.80 (+45%) | 17.44 (+14%) | 15.04 (+6%) | 0.24 (+89%) | 0.034 (+24%) |
| 21 | 1.06 (+31%) | 6.58 (+54%) | 0.045 (-48%) | 0.81 (+46%) | 17.71 (+14%) | 15.07 (+6%) | 0.24 (+85%) | 0.035 (+26%) |
| 22 | 1.07 (+31%) | 6.63 (+50%) | 0.046 (-52%) | 0.82 (+46%) | 17.88 (+15%) | 15.11 (+5%) | 0.24 (+79%) | 0.035 (+27%) |
| 23 | 1.08 (+31%) | 6.67 (+45%) | 0.047 (-50%) | 0.83 (+46%) | 18.09 (+15%) | 15.15 (+4%) | 0.24 (+63%) | 0.036 (+28%) |
| 24 | 1.08 (+28%) | 6.68 (+42%) | 0.047 (-52%) | 0.83 (+46%) | 18.13 (+15%) | 15.19 (+5%) | 0.24 (-2%) | 0.036 (+28%) |

## By fold at +24 h (MAE; Brier for rain)

| Metric | Model | 2025Q1 | 2025Q2 | 2025Q3 | 2025Q4 |
|---|---|---|---|---|---|
| temperature_c | random_forest | 1.182 | 1.022 | 0.832 | 1.273 |
| temperature_c | persistence | 1.842 | 1.336 | 0.987 | 1.807 |
| temperature_c | gfs_forecast | 1.940 | 1.117 | 0.744 | 2.418 |
| relative_humidity_pct | random_forest | 8.366 | 5.946 | 4.235 | 8.215 |
| relative_humidity_pct | persistence | 15.942 | 9.375 | 5.010 | 15.928 |
| relative_humidity_pct | gfs_forecast | 18.501 | 9.393 | 9.868 | 18.800 |
| precipitation_mm | random_forest | 0.002 | 0.055 | 0.119 | 0.013 |
| precipitation_mm | persistence | 0.001 | 0.038 | 0.156 | 0.004 |
| precipitation_mm | gfs_forecast | 0.000 | 0.037 | 0.082 | 0.004 |
| wind_speed_ms | random_forest | 0.770 | 0.888 | 0.834 | 0.826 |
| wind_speed_ms | persistence | 1.586 | 1.989 | 1.497 | 1.758 |
| wind_speed_ms | gfs_forecast | 1.207 | 1.813 | 1.856 | 1.241 |
| wind_direction_deg | random_forest | 22.901 | 14.285 | 14.684 | 21.169 |
| wind_direction_deg | persistence | 51.441 | 29.876 | 27.985 | 66.145 |
| wind_direction_deg | gfs_forecast | 24.537 | 14.942 | 14.764 | 31.966 |
| us_aqi | random_forest | 17.248 | 12.897 | 9.521 | 21.112 |
| us_aqi | persistence | 21.719 | 14.047 | 7.482 | 20.539 |
| uv_index | random_forest | 0.185 | 0.267 | 0.376 | 0.131 |
| uv_index | persistence | 0.130 | 0.284 | 0.431 | 0.097 |
| rain_occurrence | random_forest | 0.002 | 0.026 | 0.104 | 0.010 |
| rain_occurrence | persistence | 0.003 | 0.036 | 0.268 | 0.015 |
| rain_occurrence | gfs_forecast | 0.001 | 0.033 | 0.151 | 0.011 |

## Where it is weak

- **Precipitation amount:** higher MAE than the GFS forecast at every horizon,
  though lower RMSE. With about 5% wet hours, MAE rewards predicting zero.
  R² is negative.
- **Rain occurrence:** better Brier score, but recall is about 0.12 at the 0.5
  threshold. A threshold has not been tuned.
- **US AQI:** worse MAE than persistence for horizons 1-11, slightly better at
  +24 h; R² about 0.2.
- **UV:** at +24 h no better than persistence.
- All scores are against ERA5 and CAMS model values, not stations.

## Cost and saved models

36 fold fits took 1,693 s of fitting. The nine final fits run took 547 s in all,
with 513 MB peak memory; the fold run's peak was not recorded (one fit alone
peaked at 409 MB). Models are in `models/random_forest/` (35 MB, ignored by Git),
each with a JSON file of features, settings, library versions and input hashes.
They are fitted on labels readable before 2026. Load only files you built:
joblib files can run code.

| Model | Training rows | Fit s | Size MB |
|---|---|---|---|
| precipitation_mm | 405228 | 50.4 | 1.0 |
| rain_occurrence | 405228 | 9.5 | 1.6 |
| relative_humidity_pct | 405228 | 63.4 | 5.0 |
| temperature_c | 405228 | 75.6 | 5.4 |
| us_aqi | 406932 | 58.7 | 4.1 |
| uv_index | 406932 | 70.4 | 4.0 |
| wind_speed_ms | 405228 | 68.4 | 5.1 |
| wind_u_ms | 405228 | 67.3 | 4.8 |
| wind_v_ms | 405228 | 74.4 | 4.9 |
