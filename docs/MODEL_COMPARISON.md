# Model comparison (Phase 5E)

27 December 2026. Random Forest, SARIMAX and LSTM on the 2025 quarterly folds.
2026 was not used here.

    python scripts/compare_models.py          # offline
    python scripts/compare_models.py --live   # also forecasts the current hour

Full scores by model, metric, fold and horizon are in
`data/processed/comparison/by_horizon.csv`.

## Checks

- Every model and baseline is scored on the same rows; baseline scores agree
  across the three training scripts.
- 90 training partitions: labels
  readable by the cutoff, 72 h embargo, nothing from 2026.
- 45 LSTM scalers equal those recomputed from
  their own training rows.
- Issue features at 9 sampled
  hours do not change when later values are removed.
- The refitted rainfall forests reproduce the stored scores.
- SARIMAX orders were first chosen using some labels not yet published at the
  2025 Q1 cutoff. Rescored without them (Phase 5F), every order is unchanged.

Seasonal naive is left out of every ranking: its input is not published at the
issue time.

## Proposed champions

| Target | Champion | Why | Caveat |
|---|---|---|---|
| Temperature | Random Forest | Lowest pooled error, lowest at 23 of 24 horizons | LSTM is within 0.01 C and wins 2 of 4 folds |
| Humidity | LSTM | Lowest at all 24 horizons | About equal to the forest in Q1 and Q4 |
| Rainfall amount | LSTM | Lowest RMSE | GFS has slightly lower MAE at 22 of 24 horizons; all zeros lower still |
| Rain probability | Random Forest | Best Brier and PR-AUC | Misses most wet hours at 0.5 |
| Wind speed | LSTM | Beats the forest in all 4 folds (all horizons) | At +24 h alone, 2 of 4 |
| Wind direction | LSTM | Lowest at all 24 horizons | Loses Q2 to the forest |
| US AQI | LSTM | Lowest at all 24 horizons | Overfits after 1 or 2 epochs |
| UV index | Random Forest | Needs no history, far cheaper, quarters split 2 to 2 | SARIMAX is 0.007 better on the folds |

These were chosen on the 2025 folds, so those figures are optimistic for the
champions. They are not an independent evaluation.

## All horizons pooled

MAE; Brier score for rain.

| Metric | Random Forest | LSTM | SARIMAX | Persistence | GFS | Seasonal naive* |
|---|---|---|---|---|---|---|
| Temperature (C) | 1.042 | 1.051 | 1.155 | 3.925 | 1.519 | 0.844 |
| Humidity (%) | 6.38 | 6.13 | 8.95 | 19.64 | 14.25 | 7.227 |
| Rainfall (mm) | 0.041 | 0.031 | 0.045 | 0.050 | 0.031 | 0.041 |
| Rain (Brier) | 0.034 | 0.038 | - | 0.082 | 0.045 | 0.057 |
| Wind speed (m/s) | 0.770 | 0.747 | 1.176 | 1.868 | 1.411 | 1.155 |
| Direction (deg) | 16.9 | 16.4 | 30.6 | 50.3 | 19.7 | 25.9 |
| US AQI | 14.74 | 11.79 | 12.92 | 14.76 | - | 11.524 |
| UV index | 0.240 | 0.316 | 0.233 | 2.322 | - | 0.189 |

\* Offline diagnostic only: not published at the issue time, never a candidate.

## +24 h

| Metric | Random Forest | LSTM | SARIMAX | Persistence | GFS | Seasonal naive* |
|---|---|---|---|---|---|---|
| Temperature (C) | 1.077 | 1.083 | 1.171 | 1.491 | 1.554 | 0.844 |
| Humidity (%) | 6.68 | 6.50 | 9.03 | 11.55 | 14.13 | 7.225 |
| Rainfall (mm) | 0.047 | 0.031 | 0.045 | 0.050 | 0.031 | 0.041 |
| Rain (Brier) | 0.036 | 0.038 | - | 0.081 | 0.049 | 0.057 |
| Wind speed (m/s) | 0.830 | 0.835 | 1.182 | 1.708 | 1.530 | 1.158 |
| Direction (deg) | 18.1 | 17.8 | 30.6 | 43.3 | 21.3 | 26.0 |
| US AQI | 15.19 | 12.92 | 13.84 | 15.92 | - | 11.513 |
| UV index | 0.240 | 0.331 | 0.235 | 0.236 | - | 0.190 |

\* Offline diagnostic only: not published at the issue time, never a candidate.

## Champion by horizon

MAE (Brier for rain) of the proposed champion, folds pooled.

| h | Temperature (C) | Humidity (%) | Rainfall (mm) | Rain (Brier) | Wind speed (m/s) | Direction (deg) | US AQI | UV index |
|---|---|---|---|---|---|---|---|---|
| 1 | 1.033 | 5.85 | 0.031 | 0.034 | 0.713 | 15.7 | 10.78 | 0.241 |
| 2 | 1.033 | 5.84 | 0.031 | 0.034 | 0.710 | 15.7 | 10.89 | 0.241 |
| 3 | 1.034 | 5.83 | 0.031 | 0.034 | 0.710 | 15.8 | 10.99 | 0.241 |
| 4 | 1.036 | 5.84 | 0.031 | 0.034 | 0.710 | 15.8 | 11.07 | 0.241 |
| 5 | 1.036 | 5.85 | 0.031 | 0.034 | 0.711 | 15.9 | 11.15 | 0.241 |
| 6 | 1.036 | 5.87 | 0.031 | 0.034 | 0.712 | 16.0 | 11.22 | 0.241 |
| 7 | 1.037 | 5.91 | 0.031 | 0.034 | 0.713 | 16.1 | 11.30 | 0.241 |
| 8 | 1.037 | 5.96 | 0.031 | 0.034 | 0.715 | 16.1 | 11.38 | 0.241 |
| 9 | 1.036 | 6.00 | 0.031 | 0.034 | 0.717 | 16.1 | 11.47 | 0.241 |
| 10 | 1.036 | 6.03 | 0.031 | 0.034 | 0.720 | 16.0 | 11.56 | 0.240 |
| 11 | 1.036 | 6.08 | 0.031 | 0.034 | 0.723 | 16.1 | 11.65 | 0.240 |
| 12 | 1.035 | 6.13 | 0.031 | 0.034 | 0.727 | 16.1 | 11.74 | 0.240 |
| 13 | 1.036 | 6.17 | 0.031 | 0.034 | 0.732 | 16.1 | 11.82 | 0.240 |
| 14 | 1.036 | 6.19 | 0.031 | 0.034 | 0.737 | 16.2 | 11.89 | 0.240 |
| 15 | 1.035 | 6.21 | 0.032 | 0.034 | 0.741 | 16.2 | 11.96 | 0.240 |
| 16 | 1.034 | 6.23 | 0.031 | 0.034 | 0.746 | 16.4 | 12.03 | 0.240 |
| 17 | 1.033 | 6.26 | 0.031 | 0.034 | 0.749 | 16.4 | 12.11 | 0.240 |
| 18 | 1.041 | 6.32 | 0.031 | 0.034 | 0.763 | 16.7 | 12.22 | 0.240 |
| 19 | 1.046 | 6.36 | 0.031 | 0.034 | 0.780 | 16.8 | 12.33 | 0.240 |
| 20 | 1.049 | 6.39 | 0.031 | 0.034 | 0.795 | 17.0 | 12.45 | 0.239 |
| 21 | 1.060 | 6.40 | 0.031 | 0.035 | 0.808 | 17.2 | 12.57 | 0.240 |
| 22 | 1.068 | 6.43 | 0.031 | 0.035 | 0.819 | 17.5 | 12.69 | 0.240 |
| 23 | 1.077 | 6.48 | 0.031 | 0.036 | 0.833 | 17.8 | 12.83 | 0.240 |
| 24 | 1.077 | 6.50 | 0.031 | 0.036 | 0.835 | 17.8 | 12.92 | 0.240 |

## Stability by quarter

Champion against the next best of the three model families, all horizons.

| Metric | Champion | Runner-up | Folds won | Champion Q1 to Q4 | Runner-up Q1 to Q4 |
|---|---|---|---|---|---|
| Temperature (C) | Random Forest | LSTM | 2 of 4 | 1.149 / 0.973 / 0.816 / 1.232 | 1.125 / 0.963 / 0.824 / 1.291 |
| Humidity (%) | LSTM | Random Forest | 2 of 4 | 7.88 / 5.14 / 3.54 / 7.99 | 7.84 / 5.60 / 4.11 / 7.97 |
| Rainfall (mm) | LSTM | Random Forest | 2 of 4 | 0.005 / 0.038 / 0.071 / 0.012 | 0.002 / 0.048 / 0.105 / 0.009 |
| Rain (Brier) | Random Forest | LSTM | 4 of 4 | 0.002 / 0.024 / 0.103 / 0.008 | 0.002 / 0.026 / 0.113 / 0.008 |
| Wind speed (m/s) | LSTM | Random Forest | 4 of 4 | 0.727 / 0.771 / 0.769 / 0.719 | 0.739 / 0.806 / 0.778 / 0.757 |
| Direction (deg) | LSTM | Random Forest | 3 of 4 | 20.1 / 14.5 / 12.9 / 18.5 | 20.8 / 14.0 / 13.6 / 19.7 |
| US AQI | LSTM | SARIMAX | 3 of 4 | 14.28 / 9.93 / 5.48 / 17.51 | 17.24 / 11.04 / 6.32 / 17.15 |
| UV index | Random Forest | SARIMAX | 2 of 4 | 0.180 / 0.271 / 0.373 / 0.136 | 0.191 / 0.273 / 0.358 / 0.109 |

## Rainfall

4.7% of scored hours are wet (0.1 mm or more). Folds and horizons pooled;
precision, recall and F1 at probability 0.5.

| Source | Prec. | Recall | F1 | PR-AUC | Brier | MAE | RMSE | Wet MAE | Wet bias | 0.1-1 | 1-5 | 5+ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Random Forest | 0.67 | 0.12 | 0.21 | 0.42 | 0.034 | 0.041 | 0.302 | 0.548 | -0.292 | 0.28 | 1.53 | 8.0 |
| LSTM | 0.66 | 0.15 | 0.25 | 0.34 | 0.038 | 0.031 | 0.285 | 0.506 | -0.440 | 0.19 | 1.67 | 8.8 |
| SARIMAX | 0.71 | 0.04 | 0.08 | 0.07 | 0.046 | 0.045 | 0.291 | 0.493 | -0.492 | 0.15 | 1.84 | 9.0 |
| GFS | 0.58 | 0.15 | 0.24 | 0.13 | 0.045 | 0.031 | 0.372 | 0.553 | -0.394 | 0.25 | 1.73 | 8.1 |
| Persistence | 0.12 | 0.12 | 0.12 | 0.06 | 0.082 | 0.050 | 0.416 | 0.559 | -0.500 | 0.22 | 1.89 | 9.0 |
| Monthly climatology | 0.00 | 0.00 | 0.00 | 0.12 | 0.046 | 0.043 | 0.295 | 0.510 | -0.477 | 0.17 | 1.85 | 9.0 |
| Climatology | 0.00 | 0.00 | 0.00 | 0.04 | 0.046 | 0.045 | 0.294 | 0.527 | -0.527 | 0.18 | 1.89 | 9.0 |
| Always zero | 0.00 | 0.00 | 0.00 | 0.05 | 0.047 | 0.026 | 0.295 | 0.544 | -0.544 | 0.20 | 1.91 | 9.1 |

- The forest and LSTM rank wet hours far better than GFS or climatology.
- Every source underestimates rain on wet hours. None has skill above 5 mm
  (144 rows, 6 distinct hours).
- Climatology is the wet fraction (or mean amount) of each fold's training rows.

### Thresholds and two-stage forecasts

The threshold for a quarter is the best F1 on the earlier quarters' saved
forecasts, using only labels readable by then. Scored on Q2 to Q4. "Gated"
gives the predicted amount only where the probability passes the threshold.

| Model | Chosen Q2/Q3/Q4 | P/R/F1 at 0.5 | P/R/F1 chosen | MAE direct | MAE gated | MAE zero |
|---|---|---|---|---|---|---|
| LSTM | 0.8 / 0.02 / 0.18 | 0.66 / 0.16 / 0.25 | 0.18 / 0.67 / 0.28 | 0.040 | 0.035 | 0.034 |
| Random Forest | 0.02 / 0.04 / 0.22 | 0.67 / 0.12 / 0.21 | 0.14 / 0.94 / 0.25 | 0.054 | 0.052 | 0.034 |

Thresholds are unstable and buy recall by losing most of the precision. Serve
the probability; do not adopt a tuned threshold.

A two-stage model (occurrence, then amount on wet hours) is possible but weakly
supported: training folds hold 467 to 858 distinct wet hours, and
the validation quarters 3, 72, 318, 18. Gating does not beat all zeros. Not
recommended now.

## LSTM training curves: US AQI and UV

Inner losses in standardized units. "Predict mean" is the loss of always
predicting the training mean.

| Fit | Best epoch | Training loss | Validation first / best / last | Predict mean |
|---|---|---|---|---|
| us_aqi | 1 of 4 | 0.50 to 0.24 | 0.935 / 0.935 / 1.242 | 2.38 |
| us_aqi_2025Q1 | 1 of 4 | 0.63 to 0.25 | 0.944 / 0.944 / 1.631 | 2.02 |
| us_aqi_2025Q2 | 2 of 5 | 0.55 to 0.19 | 0.735 / 0.689 / 0.817 | 1.74 |
| us_aqi_2025Q3 | 1 of 4 | 0.52 to 0.24 | 0.455 / 0.455 / 0.491 | 0.61 |
| us_aqi_2025Q4 | 1 of 4 | 0.52 to 0.25 | 0.092 / 0.092 / 0.161 | 0.25 |
| uv_index | 15 of 15 | 0.36 to 0.02 | 0.091 / 0.018 / 0.018 | 0.60 |
| uv_index_2025Q1 | 10 of 13 | 0.55 to 0.02 | 0.288 / 0.061 / 0.076 | 0.54 |
| uv_index_2025Q2 | 5 of 8 | 0.48 to 0.03 | 0.188 / 0.045 / 0.046 | 0.78 |
| uv_index_2025Q3 | 9 of 12 | 0.43 to 0.02 | 0.342 / 0.071 / 0.071 | 1.65 |
| uv_index_2025Q4 | 7 of 10 | 0.39 to 0.02 | 0.146 / 0.091 / 0.104 | 0.63 |

- US AQI: training loss keeps falling while validation loss rises after epoch 1
  or 2. That is overfitting or a shift between periods, not underfitting. Even
  so, every fit beats predicting the mean.
- UV: folds stopped by patience. The final model was still improving at epoch
  15, so it may be underfitted.

## Inference

One 24-hour forecast for one target, one thread.

| Model | Milliseconds | File KB |
|---|---|---|
| Random Forest | 10 to 11 | 994 to 5365 |
| LSTM | 3 to 3 | 37 to 38 |
| SARIMAX | 56 to 337 | 1.1 to 1.5 |

- One-hour lstm inference equals batch inference.
- Live run at 2026-12-26 19:00 UTC: 26 model forecasts from current
  Open-Meteo inputs, none non-finite, no empty input values.
- Random Forest and LSTM need only those live inputs.
- SARIMAX also needs observed history. The local files are 188 h old, against
  the 144 h (weather) and 24 h (air) assumed in evaluation; accuracy at that
  age is unmeasured. Splicing the live APIs' last 16 days onto it restores 24 h
  for air quality (`RETROSPECTIVE_EVALUATION.md`); the live script does not yet.

Reload and path checks show that saved models run and repeat themselves. They
say nothing about accuracy. The live forecast has no observations to score yet.

## Retraining

- 2026 results are in `RETROSPECTIVE_EVALUATION.md`.
- Before serving, refit the champions with data up to the latest readable date,
  after the 2026 retrospective evaluation.
- Optional: an LSTM US AQI run with a lower learning rate or dropout, fixed in
  advance and judged on the inner windows only.
