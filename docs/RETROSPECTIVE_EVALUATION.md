# Retrospective evaluation on 2026 (Phase 5F)

2026 was inspected earlier (`EDA_REPORT.md`, `FORECAST_GAP.md`), so this is a
retrospective test, not an unseen one.

    python scripts/evaluate_2026.py

## Freeze

Champions, rules and hashes of the models, inputs and scoring script were written
to `evaluation_freeze.json` at 2026-12-26T19:21:32 UTC; the models were first
scored on 2026 at 2026-12-26T19:22:26 UTC. Files were unchanged afterwards:
true. The freeze file is local until committed, and it does not hash the
library code in `src/`.

- Primary metric: MAE; RMSE for rainfall (all zeros already won on MAE in 2025);
  Brier for rain probability. All horizons pooled; +24 h also reported.
- A champion passes if it beats every applicable simple baseline (persistence,
  GFS, climatology, always zero).
- A primary metric more than 20% worse than in 2025 is flagged.
- No champion, threshold (0.5) or model changes from 2026 results.

## Data

Issue times 2026-01-01 onwards, targets to 2026-12-18: 202,176 rows
(193,879 for wind direction), 7,176 of them wet. Every source is scored on
the same rows. Models are the saved final fits (cutoff 1 January 2026).
Climatology is the month-by-hour mean of values readable at the cutoff.

## Champions

| Target | Champion | Metric | Pooled | Best simple |  | +24 h | Best simple |  |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | Forest | MAE | 0.817 | 1.293 (GFS) | pass | 0.847 | 1.342 (GFS) | pass |
| Humidity (%) | LSTM | MAE | 5.46 | 9.61 (Climatology) | pass | 5.73 | 9.62 (Climatology) | pass |
| Rainfall (mm) | LSTM | RMSE | 0.0510 | 0.0509 (Always zero) | **fail** | 0.0509 | 0.0509 (Always zero) | pass |
| Rain (Brier) | Forest | Brier | 0.0341 | 0.0355 (Always zero) | pass | 0.0343 | 0.0355 (Always zero) | pass |
| Wind speed (m/s) | LSTM | MAE | 0.711 | 1.242 (Climatology) | pass | 0.781 | 1.243 (Climatology) | pass |
| Direction (deg) | LSTM | MAE | 12.1 | 15.6 (GFS) | pass | 13.4 | 16.6 (GFS) | pass |
| US AQI | LSTM | MAE | 10.19 | 12.87 (Persistence) | pass | 11.01 | 13.37 (Climatology) | pass |
| UV index | Forest | MAE | 0.199 | 0.210 (Climatology) | pass | 0.202 | 0.210 (Climatology) | pass |

## Change from 2025

"Skill" is the improvement over the best simple baseline. 2025 figures come from
the quarterly fold models, 2026 from the final models.

| Target | Champion | 2025 | 2026 | Change | Skill 2025 | Skill 2026 |
|---|---|---|---|---|---|---|
| Temperature (C) | Forest | 1.042 | 0.817 | -22% | +31% | +37% |
| Humidity (%) | LSTM | 6.13 | 5.46 | -11% | +43% | +43% |
| Rainfall (mm) | LSTM | 0.2846 | 0.0510 | -82% | +4% | -0% |
| Rain (Brier) | Forest | 0.0343 | 0.0341 | -1% | +24% | +4% |
| Wind speed (m/s) | LSTM | 0.747 | 0.711 | -5% | +39% | +43% |
| Direction (deg) | LSTM | 16.4 | 12.1 | -26% | +17% | +22% |
| US AQI | LSTM | 11.79 | 10.19 | -14% | +20% | +21% |
| UV index | Forest | 0.240 | 0.199 | -17% | +2% | +5% |

No champion is flagged. Simple baselines also improved on most targets, so lower
errors partly reflect an easier, drier year.

## Champions by quarter of 2026

| Target | Champion | Q1 | Q2 | Q3 | Q4 |
|---|---|---|---|---|---|
| Temperature (C) | Forest | 0.922 | 0.699 | 0.770 | 0.891 |
| Humidity (%) | LSTM | 6.71 | 4.73 | 4.17 | 6.40 |
| Rainfall (mm) | LSTM | 0.0683 | 0.0627 | 0.0351 | 0.0162 |
| Rain (Brier) | Forest | 0.0121 | 0.0320 | 0.0768 | 0.0094 |
| Wind speed (m/s) | LSTM | 0.761 | 0.741 | 0.696 | 0.634 |
| Direction (deg) | LSTM | 15.7 | 8.7 | 9.0 | 16.3 |
| US AQI | LSTM | 13.69 | 9.17 | 5.95 | 12.40 |
| UV index | Forest | 0.161 | 0.200 | 0.317 | 0.102 |

## All sources, pooled

\* Offline diagnostic only: not published at the issue time, never a candidate.

### MAE (circular for direction)

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 0.817 | 0.871 | 1.241 | 3.558 | 1.293 | 1.381 | - | 0.849 |
| Humidity (%) | 5.36 | 5.46 | 8.39 | 19.29 | 11.50 | 9.61 | - | 6.61 |
| Rainfall (mm) | 0.0319 | 0.0053 | 0.0288 | 0.0099 | 0.0072 | 0.0271 | 0.0052 | 0.0087 |
| Wind speed (m/s) | 0.736 | 0.711 | 1.143 | 1.817 | 1.451 | 1.242 | - | 1.140 |
| Direction (deg) | 12.3 | 12.1 | 26.0 | 41.9 | 15.6 | 28.0 | - | 23.2 |
| US AQI | 13.99 | 10.19 | 11.57 | 12.87 | - | 13.36 | - | 10.62 |
| UV index | 0.199 | 0.248 | 0.223 | 2.402 | - | 0.210 | - | 0.186 |

### RMSE

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 1.081 | 1.135 | 1.693 | 4.708 | 1.774 | 1.867 | - | 1.240 |
| Humidity (%) | 7.22 | 7.16 | 11.49 | 25.33 | 14.77 | 12.92 | - | 10.16 |
| Rainfall (mm) | 0.1090 | 0.0510 | 0.0592 | 0.0717 | 0.0740 | 0.0719 | 0.0509 | 0.0706 |
| Wind speed (m/s) | 0.956 | 0.924 | 1.450 | 2.290 | 1.718 | 1.585 | - | 1.515 |
| Direction (deg) | 21.2 | 21.2 | 42.8 | 63.5 | 27.8 | 46.1 | - | 41.3 |
| US AQI | 19.37 | 14.17 | 16.19 | 18.38 | - | 18.06 | - | 15.45 |
| UV index | 0.496 | 0.527 | 0.510 | 3.610 | - | 0.509 | - | 0.502 |

### R²

Not defined for direction.

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 0.953 | 0.948 | 0.884 | 0.102 | 0.873 | 0.859 | - | 0.938 |
| Humidity (%) | 0.859 | 0.861 | 0.643 | -0.734 | 0.410 | 0.549 | - | 0.721 |
| Rainfall (mm) | -3.631 | -0.013 | -0.367 | -1.005 | -1.139 | -1.014 | -0.010 | -0.944 |
| Wind speed (m/s) | 0.781 | 0.795 | 0.496 | -0.258 | 0.293 | 0.397 | - | 0.450 |
| US AQI | 0.047 | 0.490 | 0.335 | 0.142 | - | 0.172 | - | 0.394 |
| UV index | 0.963 | 0.959 | 0.961 | -0.939 | - | 0.962 | - | 0.962 |

## All sources, +24 h

### MAE

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 0.847 | 0.893 | 1.257 | 1.614 | 1.342 | 1.381 | - | 0.849 |
| Humidity (%) | 5.64 | 5.73 | 8.40 | 11.52 | 11.53 | 9.62 | - | 6.61 |
| Rainfall (mm) | 0.0362 | 0.0052 | 0.0288 | 0.0100 | 0.0084 | 0.0271 | 0.0052 | 0.0086 |
| Wind speed (m/s) | 0.802 | 0.781 | 1.148 | 1.594 | 1.557 | 1.243 | - | 1.141 |
| Direction (deg) | 13.5 | 13.4 | 26.0 | 35.8 | 16.6 | 28.1 | - | 23.2 |
| US AQI | 14.83 | 11.01 | 12.30 | 13.97 | - | 13.37 | - | 10.60 |
| UV index | 0.202 | 0.247 | 0.225 | 0.228 | - | 0.210 | - | 0.186 |

### RMSE

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 1.133 | 1.170 | 1.716 | 2.280 | 1.841 | 1.867 | - | 1.240 |
| Humidity (%) | 7.71 | 7.59 | 11.52 | 16.41 | 14.99 | 12.92 | - | 10.16 |
| Rainfall (mm) | 0.1233 | 0.0509 | 0.0592 | 0.0717 | 0.0855 | 0.0719 | 0.0509 | 0.0706 |
| Wind speed (m/s) | 1.047 | 1.022 | 1.456 | 2.027 | 1.859 | 1.585 | - | 1.515 |
| Direction (deg) | 23.6 | 23.5 | 42.9 | 57.8 | 29.0 | 46.1 | - | 41.3 |
| US AQI | 20.24 | 15.41 | 17.08 | 19.58 | - | 18.07 | - | 15.39 |
| UV index | 0.504 | 0.509 | 0.512 | 0.610 | - | 0.508 | - | 0.503 |

### R²

| Metric | Forest | LSTM | SARIMAX | Persistence | GFS | Climatology | Always zero | Seasonal naive* |
|---|---|---|---|---|---|---|---|---|
| Temperature (C) | 0.948 | 0.945 | 0.881 | 0.790 | 0.863 | 0.859 | - | 0.938 |
| Humidity (%) | 0.839 | 0.844 | 0.642 | 0.272 | 0.393 | 0.549 | - | 0.721 |
| Rainfall (mm) | -4.934 | -0.010 | -0.367 | -1.007 | -1.853 | -1.014 | -0.010 | -0.943 |
| Wind speed (m/s) | 0.737 | 0.750 | 0.492 | 0.015 | 0.171 | 0.398 | - | 0.450 |
| US AQI | -0.037 | 0.399 | 0.262 | 0.030 | - | 0.173 | - | 0.401 |
| UV index | 0.962 | 0.961 | 0.961 | 0.945 | - | 0.962 | - | 0.962 |

## Rain occurrence

SARIMAX gives yes/no only, so it has no Brier score or PR-AUC. For other yes/no
sources Brier equals the error rate.

### Pooled

| Source | Precision | Recall | F1 | Brier | PR-AUC |
|---|---|---|---|---|---|
| Forest | 0.028 | 0.002 | 0.003 | 0.034 | 0.119 |
| LSTM | 0.120 | 0.017 | 0.029 | 0.035 | 0.114 |
| SARIMAX | 0.078 | 0.001 | 0.001 | - | - |
| Persistence | 0.068 | 0.069 | 0.068 | 0.067 | - |
| GFS | 0.292 | 0.050 | 0.086 | 0.038 | - |
| Climatology | 0.065 | 0.007 | 0.012 | 0.039 | 0.068 |
| Always zero | 0.000 | 0.000 | 0.000 | 0.035 | - |
| Seasonal naive* | 0.237 | 0.237 | 0.237 | 0.054 | - |

### +24 h

| Source | Precision | Recall | F1 | Brier | PR-AUC |
|---|---|---|---|---|---|
| Forest | 0.077 | 0.003 | 0.006 | 0.034 | 0.121 |
| LSTM | 0.107 | 0.010 | 0.018 | 0.034 | 0.115 |
| SARIMAX | 0.333 | 0.003 | 0.007 | - | - |
| Persistence | 0.062 | 0.064 | 0.063 | 0.067 | - |
| GFS | 0.256 | 0.067 | 0.106 | 0.040 | - |
| Climatology | 0.065 | 0.007 | 0.012 | 0.039 | 0.068 |
| Always zero | 0.000 | 0.000 | 0.000 | 0.035 | - |
| Seasonal naive* | 0.237 | 0.237 | 0.237 | 0.054 | - |

## Every source against 2025 (primary metric, pooled)

| Metric | Source | 2025 | 2026 | Change |
|---|---|---|---|---|
| Temperature (C) | Forest | 1.042 | 0.817 | -22% |
| Temperature (C) | LSTM | 1.051 | 0.871 | -17% |
| Temperature (C) | SARIMAX | 1.155 | 1.241 | +7% |
| Temperature (C) | Persistence | 3.925 | 3.558 | -9% |
| Temperature (C) | GFS | 1.519 | 1.293 | -15% |
| Temperature (C) | Climatology | 1.697 | 1.381 | -19% |
| Temperature (C) | Seasonal naive* | 0.844 | 0.849 | +1% |
| Humidity (%) | Forest | 6.38 | 5.36 | -16% |
| Humidity (%) | LSTM | 6.13 | 5.46 | -11% |
| Humidity (%) | SARIMAX | 8.95 | 8.39 | -6% |
| Humidity (%) | Persistence | 19.64 | 19.29 | -2% |
| Humidity (%) | GFS | 14.25 | 11.50 | -19% |
| Humidity (%) | Climatology | 10.74 | 9.61 | -11% |
| Humidity (%) | Seasonal naive* | 7.23 | 6.61 | -9% |
| Rainfall (mm) | Forest | 0.3021 | 0.1090 | -64% |
| Rainfall (mm) | LSTM | 0.2846 | 0.0510 | -82% |
| Rainfall (mm) | SARIMAX | 0.2911 | 0.0592 | -80% |
| Rainfall (mm) | Persistence | 0.4156 | 0.0717 | -83% |
| Rainfall (mm) | GFS | 0.3715 | 0.0740 | -80% |
| Rainfall (mm) | Climatology | 0.2953 | 0.0719 | -76% |
| Rainfall (mm) | Always zero | 0.2951 | 0.0509 | -83% |
| Rainfall (mm) | Seasonal naive* | 0.3763 | 0.0706 | -81% |
| Rain (Brier) | Forest | 0.0343 | 0.0341 | -1% |
| Rain (Brier) | LSTM | 0.0376 | 0.0351 | -6% |
| Rain (Brier) | Persistence | 0.0823 | 0.0668 | -19% |
| Rain (Brier) | GFS | 0.0448 | 0.0380 | -15% |
| Rain (Brier) | Climatology | 0.0463 | 0.0391 | -16% |
| Rain (Brier) | Always zero | 0.0469 | 0.0355 | -24% |
| Rain (Brier) | Seasonal naive* | 0.0569 | 0.0542 | -5% |
| Wind speed (m/s) | Forest | 0.770 | 0.736 | -4% |
| Wind speed (m/s) | LSTM | 0.747 | 0.711 | -5% |
| Wind speed (m/s) | SARIMAX | 1.176 | 1.143 | -3% |
| Wind speed (m/s) | Persistence | 1.868 | 1.817 | -3% |
| Wind speed (m/s) | GFS | 1.411 | 1.451 | +3% |
| Wind speed (m/s) | Climatology | 1.227 | 1.242 | +1% |
| Wind speed (m/s) | Seasonal naive* | 1.155 | 1.140 | -1% |
| Direction (deg) | Forest | 16.9 | 12.3 | -27% |
| Direction (deg) | LSTM | 16.4 | 12.1 | -26% |
| Direction (deg) | SARIMAX | 30.6 | 26.0 | -15% |
| Direction (deg) | Persistence | 50.3 | 41.9 | -17% |
| Direction (deg) | GFS | 19.7 | 15.6 | -21% |
| Direction (deg) | Climatology | 36.4 | 28.0 | -23% |
| Direction (deg) | Seasonal naive* | 25.9 | 23.2 | -11% |
| US AQI | Forest | 14.74 | 13.99 | -5% |
| US AQI | LSTM | 11.79 | 10.19 | -14% |
| US AQI | SARIMAX | 12.92 | 11.57 | -10% |
| US AQI | Persistence | 14.76 | 12.87 | -13% |
| US AQI | Climatology | 15.69 | 13.36 | -15% |
| US AQI | Seasonal naive* | 11.52 | 10.62 | -8% |
| UV index | Forest | 0.240 | 0.199 | -17% |
| UV index | LSTM | 0.316 | 0.248 | -21% |
| UV index | SARIMAX | 0.233 | 0.223 | -4% |
| UV index | Persistence | 2.322 | 2.402 | +3% |
| UV index | Climatology | 0.245 | 0.210 | -14% |
| UV index | Seasonal naive* | 0.189 | 0.186 | -2% |

## UV: forest against SARIMAX

Phase 5E preferred the forest because SARIMAX lacked fresh history. **That reason
was wrong.** Splicing the last 16 days from the live CAMS and forecast APIs onto
the local history gave a finite SARIMAX forecast with 24 h old history, as
assumed in evaluation (336 overlapping CAMS hours matched exactly). This needs
the local history to be under 16 days old.

The forest is kept for other reasons, fixed before 2026 was scored: no history
state, about 11 ms against 317 ms per forecast, and the 2025 quarters split 2 to
2 (SARIMAX 0.233, forest 0.240 pooled). This is a simplicity judgement. On 2026
the forest scored 0.199 and SARIMAX 0.223.

## Integrity checks

- SARIMAX order selection had used late 2024 labels not yet published at the
  2025 Q1 cutoff. Rescored on readable labels only
  (`train_sarimax.py --reselect`), every target keeps its order, so no fit,
  score or ranking changes. Temperature's four candidates were refitted because
  their parameters had not been saved.
- 90 training partitions were readable at their cutoffs; 45 LSTM and 8 final
  SARIMAX scalings match their training data; the forests use no scaling.
- Feature subsets are reproduced from pre-2025 rows alone.

## Limitations

- The choice of `gfs_seamless`, and its publication delay, were informed by
  data that includes 2026.
- Inputs are archives read later, with assumed publication delays; ERA5 and
  CAMS may have been revised.
- 2026 had a very weak monsoon, so rain results say little about a wet year.
- One seed per model. Small gaps between the forest and LSTM do not rank them.

## Deployment readiness

| Target | State |
|---|---|
| Temperature, humidity, wind speed, wind direction, US AQI | Passed; usable after a refit |
| UV index | Passed narrowly over climatology |
| Rainfall amount | Failed: no better than all zeros pooled |
| Rain probability | Passed narrowly; almost no wet hours reach 0.5 |

Not yet in place: champion refit on recent data, an inference service, model
registration and monitoring. Rain outputs should not be presented as warnings.
