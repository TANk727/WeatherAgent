# Forecasting data contract

Issue time **T** is the moment a forecast is made. A feature may be used for
target time T+h only if its value was readable at T. All times are UTC;
Karachi (UTC+05:00) is for display and calendar features.

## Targets

| Target | Source | Unit | Timestamp meaning |
|---|---|---|---|
| Temperature | ERA5 | °C | value at the hour |
| Relative humidity | ERA5 | % | value at the hour |
| Precipitation | ERA5 | mm | total of the preceding hour |
| Wind speed, direction | ERA5 | m/s, degrees from | value at the hour; model direction as u and v |
| US AQI | CAMS global | 0-500 | value at the hour, built from trailing averages |
| UV index | CAMS global | index | value as served for the hour |

ERA5 and CAMS are references, not measurements.

## Inputs

| Input | Publication delay | Available at T | Historical equivalent | Live equivalent |
|---|---|---|---|---|
| Calendar (hour, day of year) | none | for any T+h | computed | computed |
| GFS forecast for T+h | 5.4-6.5 h after run | day N rule below | Previous Runs `previous_dayN` | same field, same API |
| Other candidate forecasts (`best_match`, `ecmwf_ifs025`) | not measured | **unverified** | Previous Runs | same API |
| Weather observed up to T | ERA5: about 5-6 days | only hours up to T-6 days | ERA5 | none before then |
| CAMS AQI and pollutants up to T | about 10 h after a 00/12 UTC run | **unverified**, see risks | Air Quality archive | Air Quality API |
| CAMS UV for T+h | as above | forecast only | **no as-issued archive** | Air Quality API |
| OpenWeather current weather and pollution | near real time | yes | not available (history fails) | display only |
| AQICN station readings | varies, often stale | check age | none | display only |

Delays for GFS and CAMS are one reading of Open-Meteo's model metadata on
24 December 2026, not guarantees.

## Archived forecast lead times

Checked against individual `gfs_seamless` runs for 10 June and 10 September
2026 (temperature, humidity and wind speed all identical):

| Field | Run used | Real lead |
|---|---|---|
| `previous_day1` | last 6-hourly run at or before valid - 24 h | 24-29 h |
| `previous_day2` | same, minus 48 h | 48-53 h |
| `previous_day3` | assumed to follow the pattern (not checked) | 72-77 h |

The offsets are therefore **not** exact lead times of +1 to +24 h. With a 7 h
publication margin:

| Horizon h | Freshest field that is always available |
|---|---|
| 1-17 | `previous_day1` |
| 18-41 | `previous_day2` |
| 42-65 | `previous_day3` |
| 66-72 | `previous_day4` (not downloaded) |

For a particular T, `usable_lead_day(T, h)` in `src/data/splits.py` sometimes
allows a fresher field. Never use day 0 as a historical feature.

**Live trap:** for hours whose earlier run does not exist yet, the live API
still returns `previous_dayN`, filled with the latest run. A live pipeline must
apply the same availability rule as training, not trust the field name.

## Evaluation periods

| Period | UTC range | Use |
|---|---|---|
| Training start | 2024-01-22 | forecast leads complete |
| Validation folds | 2025 Q1, Q2, Q3, Q4 | each trained on everything before it, minus 72 h |
| Retrospective test | 2026-01-01 to 2026-12-18 | no model selection; already inspected |

The planned horizon is **1-24 hours**, so only `previous_day1` and
`previous_day2` are needed. The 72 h buffer is conservative spacing only; it
does not handle publication delays, which need per-row availability.

EDA statistics use 2024-01-01 to 2025-12-31 only. Already seen from 2026:
integrity counts, rainfall totals and the ERA5-forecast gap.

## Risks

1. **CAMS as-issued values.** The archive probably stitches successive runs, so
   a value for hour T may come from a run published after T. This was not
   verified. Until it is, lag CAMS features by at least 24 h, or show that live
   and archived values agree.
2. **UV forecasts** have no as-issued archive, so past CAMS UV must not stand
   in for a forecast of T+h.
3. **US AQI persistence.** It is dominated by 24 h PM2.5, so short horizons look
   easy. Every model must beat persistence and same-hour-yesterday.
4. **Recent gap.** ERA5 lags cannot be used live; train without them.
5. **Rain in the test year** is very weak, so test scores for rain will rest on
   few events.
