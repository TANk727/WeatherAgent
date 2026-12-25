# Historical Data (Phase 2A)

Hourly history for Karachi (24.8607, 67.0011), downloaded 25 December 2026.
Open-Meteo is approved as a supplementary, free, **non-commercial** source for
training and inference. OpenWeather and AQICN remain required integrations.

## Run

    python scripts/backfill_history.py --dry-run          # request budget
    python scripts/backfill_history.py --months 2024-08   # validate a sample
    python scripts/backfill_history.py                    # full or resume

Set `CA_BUNDLE_FILE` first if Python rejects a valid certificate. Verification
stays on. `--refresh` ignores the cache.

## Datasets (generated, ignored by Git)

| File in `data/processed/` | Data type | Grid cell | Rows | Range (UTC) |
|---|---|---|---|---|
| `era5_weather_hourly.csv` | Reanalysis | 25.0, 67.0 (about 15 km away) | 25,992 | 2024-01-01 00:00 to 2026-12-18 23:00 |
| `cams_air_quality_hourly.csv` | Modelled | 24.9, 67.0 (about 4 km away) | 26,112 | 2024-01-01 00:00 to 2026-12-23 23:00 |

Each has a `.meta.json` (units, attribution, options, audit).
`backfill_report.json` records the run. Raw monthly responses are in
`data/raw/open_meteo/<source>/YYYY-MM.json`.

Columns: `time_utc`, `time_karachi` (UTC+05:00, display only), variables,
`source`, `data_type`. The range starts at midnight UTC, which is 05:00 in
Karachi.

Units: temperature °C, humidity %, precipitation mm per hour, wind m/s,
direction degrees, `us_aqi` US AQI (0-500 scale), UV index, pollutants µg/m³.

## Audit of this download

- No absent timestamps, empty values, duplicates or out-of-range values.
- ERA5 stops 5 days before CAMS because of its publication delay. Only whole
  days with every variable present are kept.
- Rain: 1,178 hours above zero, 458.0 mm in total.

| Year | Jun-Sep hours above 0 mm | Hours of 1 mm or more | Jun-Sep mm | Year mm |
|---|---|---|---|---|
| 2024 | 411 | 46 | 168 | 192 |
| 2025 | 389 | 58 | 220 | 222 |
| 2026 (to 18 Dec) | 223 | 0 | 24 | 44 |

Coverage means every hour has a value, **not** that the values are accurate.

## Limitations

- **Rainfall is not validated against gauges.** ERA5 is a ~25 km average, so
  drizzle-sized hours are common and local downpours are smoothed. The 2026
  monsoon has no hour reaching 1 mm; check it against station reports before
  modelling heavy rain.
- The most recent ERA5 months are preliminary and can be revised. Re-run with
  `--refresh` before final training.
- CAMS global is about 45 km and 3-hourly, served hourly. It is model output,
  not measurement, and model upgrades over the period can shift its behaviour.
- UV history was returned despite documentation suggesting a shorter window.
- Karachi station readings were not used or merged.

## Intended live equivalents

| Training input | Live equivalent | Caveat |
|---|---|---|
| CAMS `us_aqi`, pollutants, UV | Open-Meteo Air Quality API | Same CAMS domain; recent values are forecasts and may later change |
| ERA5 weather | Open-Meteo forecast data | **No live ERA5.** Forecast values differ (15 Dec 2025, 07:00 UTC wind: ERA5 3.61, forecast archive 1.81 m/s) |

ERA5 is the historical reference. A model trained on it and served with
forecast data has training-serving skew, so measure that gap before modelling.
Lead-time availability and the gap to ERA5 are measured in `FORECAST_GAP.md`.
No lead-time features are built yet.

Leakage rule: when forecasting from time T, use only values that would have
been published by T. ERA5 would not yet exist for the 5 days before T.

OpenWeather pollution (1-5 scale) and AQICN readings are displayed separately
with their own labels. They are never converted or combined with `us_aqi`.

## Licensing and attribution

- [Open-Meteo](https://open-meteo.com/en/terms): free API for non-commercial
  use, under 10,000 calls/day; data under CC BY 4.0.
- Show, wherever the data appears:
  "[Weather data by Open-Meteo.com](https://open-meteo.com/)".
- ERA5: "Generated using Copernicus Climate Change Service information."
- Air quality: "Contains modified Copernicus Atmosphere Monitoring Service
  information."

## Hopsworks copies

`scripts/ingest_history.py` uploads the two reference CSVs.

- Local files are checked first: units, types, ranges, no missing values,
  unique consecutive UTC hours.
- The server is the record of progress. Each run uploads only hours that are
  not stored, in one batch per dataset, then reads everything back.
- A stored row that differs from the local file stops the run. Nothing is
  overwritten or deleted, so **revised ERA5 or CAMS values are not applied**;
  that needs a separate, approved update.
- A failed insert is retried at most twice, after waiting for running jobs and
  re-reading what is stored. A failed read stops the run.
- `ingested_at` differs between upload times and is not compared.

`available_at` is always flagged as an estimate: ERA5 hour + 6 days, CAMS hour
+ 24 hours. Neither was observed, and the CAMS publication time is unverified.

The 11 isolated CAMS zeros (CO 1, NO2 1, O3 9) are stored unchanged. Recent
months of both datasets may later be revised by the provider.
