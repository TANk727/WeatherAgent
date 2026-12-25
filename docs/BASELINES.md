# Baselines (Phase 5A)

```powershell
python scripts/run_baselines.py
```

Scored on the four 2025 validation folds. 2026 is not used. No model is trained.
References are ERA5 (weather) and CAMS (AQI, UV): modelled values, not
measurements. Outputs are in `data/processed/baselines/` (ignored by Git);
`metrics.csv` has every baseline, metric, horizon and fold.

## The baselines

| Name | Predicts target T+h with | Can run live? |
|---|---|---|
| `seasonal_naive` | reference value at T+h-24 h | **No: offline diagnostic only** |
| `persistence` | newest published reference value at T (ERA5 T-6 days, CAMS T-24 h) | yes, subject to the delay estimates |
| `gfs_forecast` | archived forecast published at T (weather only) | yes |

The seasonal naive is the assignment's baseline. It uses values not yet
published at T for every horizon (ERA5 by 6 days; CAMS by h hours), so its
scores must not be presented as achievable. At +24 h, weather persistence is the
same hour one week before the target, which is why it improves there.
A model has to beat the operational baselines; beating seasonal naive as well
would be a stronger result.

Precipitation R² is negative for all three. Rain is rare (about 5% of hours).
The baselines give yes/no rain forecasts, so their Brier score is the error
rate. Predicting "always dry" would score about 0.047.

## At +24 h (2025 folds pooled)

| Metric | Baseline | MAE | RMSE | R² |
|---|---|---|---|---|
| Temperature °C | seasonal_naive | 0.844 | 1.207 | 0.951 |
| Temperature °C | persistence | 1.491 | 2.036 | 0.861 |
| Temperature °C | gfs_forecast | 1.554 | 2.211 | 0.836 |
| Humidity % | seasonal_naive | 7.225 | 11.281 | 0.734 |
| Humidity % | persistence | 11.545 | 16.356 | 0.441 |
| Humidity % | gfs_forecast | 14.130 | 17.819 | 0.337 |
| Precipitation mm | seasonal_naive | 0.041 | 0.376 | -0.626 |
| Precipitation mm | persistence | 0.050 | 0.417 | -0.999 |
| Precipitation mm | gfs_forecast | 0.031 | 0.346 | -0.380 |
| Wind speed m/s | seasonal_naive | 1.158 | 1.545 | 0.350 |
| Wind speed m/s | persistence | 1.708 | 2.214 | -0.335 |
| Wind speed m/s | gfs_forecast | 1.530 | 1.864 | 0.054 |
| US AQI | seasonal_naive | 11.513 | 16.918 | 0.457 |
| US AQI | persistence | 15.920 | 22.288 | 0.057 |
| UV index | seasonal_naive | 0.190 | 0.556 | 0.952 |
| UV index | persistence | 0.236 | 0.660 | 0.932 |

Wind direction, circular, degrees:

| Baseline | MAE | RMSE |
|---|---|---|
| seasonal_naive | 26.0 | 43.7 |
| persistence | 43.3 | 63.6 |
| gfs_forecast | 21.3 | 34.5 |

Rain occurrence:

| Baseline | Precision | Recall | F1 | Brier |
|---|---|---|---|---|
| seasonal_naive | 0.394 | 0.392 | 0.393 | 0.057 |
| persistence | 0.131 | 0.128 | 0.129 | 0.081 |
| gfs_forecast | 0.405 | 0.116 | 0.180 | 0.049 |

## Every horizon

Cells are seasonal naive / persistence / GFS forecast. MAE, except rain (F1 and Brier).

| h | Temp | Humidity | Rain mm | Wind | Direction | AQI | UV | Rain F1 | Rain Brier |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 0.85 / 1.78 / 1.51 | 7.2 / 12.0 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.74 / 1.38 | 25.8 / 43.4 / 19.4 | 11.5 / 12.0 | 0.19 / 0.64 | 0.389 / 0.147 / 0.252 | 0.057 / 0.079 / 0.044 |
| 2 | 0.84 / 2.17 / 1.51 | 7.2 / 13.2 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.76 / 1.38 | 25.8 / 44.4 / 19.4 | 11.5 / 12.5 | 0.19 / 1.16 | 0.389 / 0.137 / 0.252 | 0.057 / 0.080 / 0.044 |
| 3 | 0.84 / 2.61 / 1.51 | 7.2 / 14.7 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.79 / 1.38 | 25.8 / 45.8 / 19.4 | 11.5 / 12.9 | 0.19 / 1.65 | 0.389 / 0.135 / 0.252 | 0.057 / 0.081 / 0.044 |
| 4 | 0.84 / 3.16 / 1.51 | 7.2 / 16.5 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.83 / 1.38 | 25.8 / 47.4 / 19.4 | 11.5 / 13.3 | 0.19 / 2.08 | 0.389 / 0.132 / 0.252 | 0.057 / 0.081 / 0.044 |
| 5 | 0.84 / 3.68 / 1.51 | 7.2 / 18.4 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.86 / 1.38 | 25.8 / 49.0 / 19.4 | 11.5 / 13.6 | 0.19 / 2.43 | 0.389 / 0.127 / 0.252 | 0.057 / 0.081 / 0.044 |
| 6 | 0.84 / 4.18 / 1.51 | 7.2 / 20.3 / 14.3 | 0.041 / 0.049 / 0.031 | 1.15 / 1.89 / 1.38 | 25.8 / 50.7 / 19.4 | 11.5 / 13.9 | 0.19 / 2.72 | 0.389 / 0.127 / 0.252 | 0.057 / 0.082 / 0.044 |
| 7 | 0.84 / 4.59 / 1.51 | 7.2 / 21.9 / 14.3 | 0.042 / 0.049 / 0.031 | 1.15 / 1.92 / 1.38 | 25.9 / 52.4 / 19.4 | 11.5 / 14.1 | 0.19 / 2.91 | 0.389 / 0.125 / 0.252 | 0.057 / 0.082 / 0.044 |
| 8 | 0.84 / 4.96 / 1.51 | 7.2 / 23.4 / 14.3 | 0.042 / 0.049 / 0.031 | 1.15 / 1.94 / 1.38 | 25.9 / 53.9 / 19.4 | 11.5 / 14.3 | 0.19 / 3.06 | 0.389 / 0.118 / 0.252 | 0.057 / 0.082 / 0.044 |
| 9 | 0.84 / 5.30 / 1.51 | 7.2 / 24.7 / 14.3 | 0.042 / 0.050 / 0.031 | 1.15 / 1.97 / 1.38 | 25.9 / 55.1 / 19.4 | 11.5 / 14.5 | 0.19 / 3.13 | 0.389 / 0.113 / 0.252 | 0.057 / 0.083 / 0.044 |
| 10 | 0.84 / 5.44 / 1.51 | 7.2 / 25.4 / 14.3 | 0.042 / 0.050 / 0.031 | 1.15 / 1.99 / 1.38 | 25.9 / 56.0 / 19.3 | 11.5 / 14.7 | 0.19 / 3.18 | 0.389 / 0.098 / 0.252 | 0.057 / 0.084 / 0.044 |
| 11 | 0.84 / 5.56 / 1.51 | 7.2 / 25.9 / 14.3 | 0.042 / 0.050 / 0.031 | 1.15 / 2.00 / 1.38 | 25.9 / 56.6 / 19.3 | 11.5 / 14.8 | 0.19 / 3.19 | 0.390 / 0.093 / 0.253 | 0.057 / 0.085 / 0.044 |
| 12 | 0.84 / 5.67 / 1.51 | 7.2 / 26.1 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 2.00 / 1.38 | 25.9 / 56.8 / 19.3 | 11.5 / 15.0 | 0.19 / 3.20 | 0.391 / 0.086 / 0.253 | 0.057 / 0.085 / 0.044 |
| 13 | 0.84 / 5.56 / 1.51 | 7.2 / 25.9 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 2.00 / 1.38 | 25.9 / 56.6 / 19.3 | 11.5 / 15.1 | 0.19 / 3.19 | 0.392 / 0.091 / 0.254 | 0.057 / 0.085 / 0.044 |
| 14 | 0.84 / 5.44 / 1.51 | 7.2 / 25.4 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 1.98 / 1.38 | 25.9 / 55.9 / 19.3 | 11.5 / 15.3 | 0.19 / 3.18 | 0.392 / 0.084 / 0.254 | 0.057 / 0.085 / 0.044 |
| 15 | 0.84 / 5.30 / 1.51 | 7.2 / 24.7 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 1.95 / 1.38 | 25.9 / 54.9 / 19.3 | 11.5 / 15.4 | 0.19 / 3.13 | 0.393 / 0.089 / 0.255 | 0.057 / 0.085 / 0.044 |
| 16 | 0.84 / 4.97 / 1.51 | 7.2 / 23.4 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 1.92 / 1.38 | 25.9 / 53.6 / 19.3 | 11.5 / 15.6 | 0.19 / 3.05 | 0.393 / 0.101 / 0.255 | 0.057 / 0.084 / 0.044 |
| 17 | 0.84 / 4.60 / 1.51 | 7.2 / 22.0 / 14.3 | 0.041 / 0.050 / 0.031 | 1.16 / 1.89 / 1.38 | 25.9 / 52.1 / 19.3 | 11.5 / 15.7 | 0.19 / 2.90 | 0.393 / 0.106 / 0.255 | 0.057 / 0.083 / 0.044 |
| 18 | 0.84 / 4.20 / 1.52 | 7.2 / 20.4 / 14.3 | 0.041 / 0.050 / 0.029 | 1.16 / 1.86 / 1.41 | 25.9 / 50.5 / 19.7 | 11.5 / 15.8 | 0.19 / 2.71 | 0.393 / 0.116 / 0.247 | 0.057 / 0.082 / 0.044 |
| 19 | 0.84 / 3.70 / 1.53 | 7.2 / 18.6 / 14.2 | 0.041 / 0.050 / 0.030 | 1.16 / 1.83 / 1.44 | 25.9 / 48.8 / 20.0 | 11.5 / 15.9 | 0.19 / 2.42 | 0.393 / 0.122 / 0.248 | 0.057 / 0.082 / 0.045 |
| 20 | 0.84 / 3.18 / 1.53 | 7.2 / 16.7 / 14.2 | 0.041 / 0.050 / 0.030 | 1.16 / 1.80 / 1.47 | 25.9 / 47.1 / 20.3 | 11.5 / 16.0 | 0.19 / 2.08 | 0.393 / 0.132 / 0.239 | 0.057 / 0.081 / 0.046 |
| 21 | 0.84 / 2.64 / 1.54 | 7.2 / 14.8 / 14.2 | 0.041 / 0.050 / 0.031 | 1.16 / 1.77 / 1.49 | 25.9 / 45.6 / 20.7 | 11.5 / 16.0 | 0.19 / 1.65 | 0.393 / 0.132 / 0.228 | 0.057 / 0.080 / 0.047 |
| 22 | 0.84 / 2.20 / 1.55 | 7.2 / 13.4 / 14.2 | 0.041 / 0.050 / 0.030 | 1.16 / 1.74 / 1.51 | 26.0 / 44.3 / 20.9 | 11.5 / 15.9 | 0.19 / 1.17 | 0.393 / 0.134 / 0.205 | 0.057 / 0.080 / 0.048 |
| 23 | 0.84 / 1.81 / 1.55 | 7.2 / 12.2 / 14.1 | 0.041 / 0.050 / 0.031 | 1.16 / 1.72 / 1.53 | 26.0 / 43.5 / 21.3 | 11.5 / 15.8 | 0.19 / 0.65 | 0.393 / 0.132 / 0.180 | 0.057 / 0.081 / 0.049 |
| 24 | 0.84 / 1.49 / 1.55 | 7.2 / 11.5 / 14.1 | 0.041 / 0.050 / 0.031 | 1.16 / 1.71 / 1.53 | 26.0 / 43.3 / 21.3 | 11.5 / 15.9 | 0.19 / 0.24 | 0.393 / 0.129 / 0.180 | 0.057 / 0.081 / 0.049 |

## Stability across folds (+24 h MAE, operational baselines)

| Metric | Baseline | 2025Q1 | 2025Q2 | 2025Q3 | 2025Q4 |
|---|---|---|---|---|---|
| Temperature °C | persistence | 1.842 | 1.336 | 0.987 | 1.807 |
| Temperature °C | gfs_forecast | 1.940 | 1.117 | 0.744 | 2.418 |
| Humidity % | persistence | 15.942 | 9.375 | 5.010 | 15.928 |
| Humidity % | gfs_forecast | 18.501 | 9.393 | 9.868 | 18.800 |
| Precipitation mm | persistence | 0.001 | 0.038 | 0.156 | 0.004 |
| Precipitation mm | gfs_forecast | 0.000 | 0.037 | 0.082 | 0.004 |
| Wind speed m/s | persistence | 1.586 | 1.989 | 1.497 | 1.758 |
| Wind speed m/s | gfs_forecast | 1.207 | 1.813 | 1.856 | 1.241 |
| US AQI | persistence | 21.719 | 14.047 | 7.482 | 20.539 |
| UV index | persistence | 0.130 | 0.284 | 0.431 | 0.097 |
| Wind direction | persistence | 51.441 | 29.876 | 27.985 | 66.145 |
| Wind direction | gfs_forecast | 24.537 | 14.942 | 14.764 | 31.966 |

## Feature subsets

One list of 40 per target (wind direction is learned as u and v), chosen from
rows usable before 2025-01-01 (the first fold's training data), so no fold is
selected on itself. Constant columns are dropped, columns are ranked by absolute
correlation, and any correlating above 0.95 with a chosen one is skipped. The
target's own forecast or newest value, horizon and target calendar are always
kept. This is a linear filter, not a model-based importance. Lists:
`feature_subsets.json`.

| Target | Features | First ranked after the forced ones |
|---|---|---|
| temperature_c | 40 | `wx_temperature_c_roll_24h_mean`, `wx_temperature_c_roll_168h_min`, `wx_temperature_c_roll_12h_mean` |
| relative_humidity_pct | 40 | `wx_relative_humidity_pct_roll_24h_mean`, `wx_relative_humidity_pct_roll_12h_max`, `wx_relative_humidity_pct_roll_12h_mean` |
| precipitation_mm | 40 | `fc_precipitation_mm_sum_24h_to_target`, `fc_precipitation_mm_sum_to_target`, `wx_precipitation_mm_sum_12h` |
| rain_occurrence | 40 | `fc_precipitation_mm_sum_24h_to_target`, `wx_precipitation_mm_sum_12h`, `wx_precipitation_mm_sum_6h` |
| wind_speed_ms | 40 | `wx_wind_speed_ms_roll_12h_mean`, `wx_wind_speed_ms_lag_0h`, `wx_wind_speed_ms_roll_6h_min` |
| wind_u_ms | 40 | `wx_wind_u_ms_roll_3h_min`, `wx_wind_u_ms_roll_12h_mean`, `wx_wind_u_ms_roll_6h_max` |
| wind_v_ms | 40 | `wx_wind_v_ms_roll_24h_mean`, `wx_wind_v_ms_roll_12h_mean`, `wx_wind_v_ms_roll_12h_min` |
| us_aqi | 40 | `aq24_pm2_5_ugm3_roll_12h_mean`, `aq24_pm2_5_ugm3_lag_0h`, `aq24_pm2_5_ugm3_roll_6h_max` |
| uv_index | 40 | `fc_temperature_change_c`, `fc_temperature_c`, `fc_relative_humidity_pct` |

## Preparation cost (this Windows machine)

| Step | Time | Note |
|---|---|---|
| Build all features (`build_features.py`) | about 8 s | measured in Phase 4B work |
| Select 9 subsets | 13.1 s | sample of every 5th issue hour |
| Score baselines | 3.5 s | |
| Load one full training matrix, 405,228 x 40 | 0.9 s | 64.8 MB float32 |

Peak process memory was 629 MB, during selection. `selection.load_matrix` reads
only the needed columns; the 623K x 462 join (about 1.2 GB) is never built.
