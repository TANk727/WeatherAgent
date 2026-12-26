# LSTM (Phase 5D)

Trained 26 December 2026 with PyTorch 2.16.0, CPU, 4 threads. Local only.

    python scripts/train_lstm.py --threads 4     # skips saved fits

Needs the output of `build_features.py`, `train_forest.py` and
`train_sarimax.py`. Delete `models/lstm/` and `data/processed/lstm/` to start
again.

## Design

- One model per target (nine; direction comes from u and v).
- Input: 48 hours to the issue time, 20 values per hour (day-1 GFS forecast,
  CAMS from 24 h before, calendar, two missing flags). No ERA5 observations.
- One LSTM layer, 32 units. A shared head joins its state with each horizon's
  forecast features and gives all 24 horizons at once.
- Windows are cut per batch from one hourly array.
- Batch 64, Adam 0.001, at most 15 epochs, patience 3.
- Rain is a probability (cross-entropy). Rainfall uses softplus, so it is never
  negative.
- A missing input becomes the training mean, with missing flags for the two
  sources and the forecast. A missing label is left out of the loss.

## Training

For each of the four 2025 folds and a final cutoff before 2026: early stopping
on the last 90 days before the cutoff, training only on labels readable before
those days; then a refit on all eligible rows for the selected number of
epochs. Scaling is fitted on each training partition. 2026 was not used.

45 fits took 28 minutes (peak memory 720 MB). The nine final models total
339 KB. Selected epochs ranged from 1 to 15 and are recorded, with each inner
loss history, in the JSON beside each model.

- No non-finite losses.
- Nine fits selected 1 epoch, including four of the five US AQI fits: more
  training did not help on the preceding 90 days.
- The final UV model reached the 15-epoch limit and may be undertrained.

Reload: each final model reproduced its Q4 predictions exactly after saving and
loading; all 36 fold models reproduced their stored forecasts in a fresh
process. CUDA is supported by the code but untested.

## +24 h results, 2025 folds pooled

MAE on identical rows (8,664; 8,225 for direction).

| Metric | LSTM | Random Forest | SARIMAX | Persistence | GFS | Seasonal naive* |
|---|---|---|---|---|---|---|
| Temperature (C) | 1.083 | 1.077 | 1.171 | 1.491 | 1.554 | 0.844 |
| Humidity (%) | 6.51 | 6.68 | 9.03 | 11.55 | 14.13 | 7.23 |
| Precipitation (mm) | 0.031 | 0.047 | 0.045 | 0.050 | 0.031 | 0.041 |
| Wind speed (m/s) | 0.835 | 0.830 | 1.182 | 1.708 | 1.530 | 1.158 |
| Wind direction (deg) | 17.8 | 18.1 | 30.6 | 43.3 | 21.3 | 26.0 |
| US AQI | 12.9 | 15.2 | 13.8 | 15.9 | - | 11.5 |
| UV index | 0.331 | 0.240 | 0.235 | 0.236 | - | 0.190 |
| Rain Brier | 0.038 | 0.036 | - | 0.081 | 0.049 | 0.057 |
| Rain F1 | 0.20 | 0.19 | 0.03 | 0.13 | 0.18 | 0.39 |

\* Offline diagnostic only: its value at target - 24 h is not yet published at
the issue time (`BASELINES.md`), so it cannot be run live.

Over all horizons pooled, LSTM MAE is below Random Forest for humidity,
precipitation, wind speed, wind direction and US AQI, and above it for
temperature (slightly) and UV. By horizon it beats Random Forest at all 24 for
humidity, precipitation, direction and US AQI, 22 for wind speed, 1 for
temperature and none for UV.

All horizons and folds: `data/processed/lstm/metrics.csv`.

## Weaknesses

- Always forecasting no rain scores MAE 0.026 mm at +24 h, better than every
  model; LSTM's RMSE (0.287) is only slightly below that of all zeros (0.296).
- Rain recall is 0.12: most wet hours are missed.
- UV is worse than Random Forest, SARIMAX and persistence.
- US AQI and UV errors vary strongly between quarters.
- One seed; differences of about 0.01 between LSTM and Random Forest
  (temperature, wind speed) are too small to rank them.
- CAMS delay is an estimate.
