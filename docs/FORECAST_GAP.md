# ERA5 versus archived forecasts

Measured 25 December 2026 for 2024-01-01 to 2026-12-18, hourly, Karachi.

    python scripts/measure_forecast_gap.py    # after backfill_history.py

Full results (all leads, variables, years, monsoon split) are in
`data/processed/forecast_gap.json`; the series are in
`data/processed/forecast_<model>_hourly.csv`. Both are ignored by Git.

**This measures disagreement with ERA5, not accuracy.** ERA5 is itself a model
product, and neither side was compared with station measurements.

Source: Open-Meteo Previous Runs API. "Day N" is the value predicted N x 24
hours before the valid time. Models: `best_match`, `gfs_seamless`,
`ecmwf_ifs025`.

## Lead availability

| Model | Days 1-3 complete from | Gaps afterwards |
|---|---|---|
| `best_match` | 21 January 2024 | none |
| `gfs_seamless` | 21 January 2024 | none |
| `ecmwf_ifs025` | 3 March 2024 (all variables, all leads) | none |

`ecmwf_ifs025` also has 3 slightly negative precipitation values (-0.03 mm).

## Day-1 gap (forecast minus ERA5)

| Measure | best_match | gfs_seamless | ecmwf_ifs025 |
|---|---|---|---|
| Temperature MAE, °C (bias) | 1.00 (-0.44) | 1.36 (+0.42) | 1.18 (-0.61) |
| Humidity MAE, points (bias) | 5.7 (-1.1) | 13.0 (-12.4) | 5.8 (-2.5) |
| Wind speed MAE, m/s (bias) | 1.42 (-1.27) | 1.42 (+1.23) | 1.46 (-1.26) |
| Wind direction MAE, degrees | 15.4 | 17.7 | 14.2 |
| ERA5 wet hours also forecast wet | 31% | 16% | 36% |
| Forecast wet hours that ERA5 has dry | 60% | 44% | 45% |

Wet means at least 0.1 mm in the hour. Direction is compared only when ERA5
wind is at least 1.5 m/s. By day 3, temperature MAE rises by about 0.1 °C and
humidity MAE by up to about 1 point.

## Is the gap stable from year to year? (day-1 wind speed bias, m/s)

| Model | 2024 | 2025 | 2026 |
|---|---|---|---|
| `best_match` | -1.33 | -0.97 | -1.53 |
| `gfs_seamless` | +1.28 | +1.14 | +1.26 |
| `ecmwf_ifs025` | -0.30 | -1.60 | -1.82 |

`ecmwf_ifs025` shifted around early 2025, so its 2024 data does not resemble
what it serves now. `gfs_seamless` changes least, and its seasonal biases (for
example about +2 °C in December) recur each year. `best_match` is a mix that
Open-Meteo can change; its latest-run (day 0) wind bias moved from +0.09 in
2024 to -1.36 in 2025.

## Decision

`gfs_seamless` is approved as a **candidate** weather input, not the only one.
All candidate datasets are kept. The input for each metric is chosen by
chronological validation on the 2025 folds (see `DATA_CONTRACT.md`).

Note that this comparison included 2026, which is now the retrospective test
period. The choice of `gfs_seamless` as a candidate therefore saw 2026 inputs.

## Availability rule for lead times

The earlier rule here ("day N is usable if h <= 24 x N") was wrong: it ignored
publication delay. `previous_dayN` comes from the last 6-hourly run at or
before valid time minus 24N hours, and a GFS run is published about 5.4 to 6.5
hours later. With a 7 hour margin, day N is always safe only up to
h = 24N - 7. See `DATA_CONTRACT.md` and `src/data/splits.py`.
