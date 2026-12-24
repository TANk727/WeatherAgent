# Validation and exploratory analysis: Karachi

Reproduce with `python scripts/run_eda.py`. Statistics and figures use
**2024-01-01 to 2025-12-31** (17,544 hours) unless stated. Weather is ERA5
reanalysis; AQI, UV and pollutants are CAMS model output. Neither is a station
measurement. Forecast data from Open-Meteo.com (CC BY 4.0); contains Copernicus
Climate Change Service and Atmosphere Monitoring Service information.

## 1. Data validation (all rows)

| Dataset | Rows | Gaps / duplicates | Missing cells | Invalid |
|---|---|---|---|---|
| ERA5 weather | 25,992 | 0 / 0 | 0 | 0 |
| CAMS air quality | 26,112 | 0 / 0 | 0 | 0 |
| `best_match`, `gfs_seamless` forecasts | 25,992 each | 0 / 0 | 7,020 each (lead columns before 21 Jan 2024) | 0 |
| `ecmwf_ifs025` forecasts | 25,992 | 0 / 0 | 19,404 (before March 2024) | 3 (rain -0.03 mm) |

All five share 25,992 hours (to 2026-12-18 23:00 UTC). UTC and Karachi columns
agree on every row, units match the metadata, and reference CSVs equal the raw
responses. Missing values arrive as null and stay empty: ERA5's 120
unpublished hours were nulls, not zeros. There are 11 isolated zeros in CAMS
CO (1), NO2 (1) and O3 (9) that look like model artefacts; they are flagged and
kept. The last months of ERA5 are preliminary and may be revised.

## 2. Descriptive statistics

| Metric | Mean | Median | SD | Min | 99th pct | Max | IQR outliers |
|---|---|---|---|---|---|---|---|
| Temperature °C | 27.2 | 28.4 | 5.5 | 8.6 | 37.2 | 40.7 | 481 |
| Humidity % | 65.9 | 71 | 21.1 | 5 | 95 | 100 | 0 |
| Precipitation mm/h | 0.02 | 0 | 0.24 | 0 | 0.6 | 11.2 | 879 |
| Wind speed m/s | 4.33 | 4.20 | 1.92 | 0.07 | 9.16 | 12.7 | 75 |
| US AQI | 87.9 | 82 | 23.2 | 47 | 156 | 181 | 757 |
| UV index | 1.63 | 0 | 2.58 | 0 | 9.6 | 11.8 | 1,280 |

Outliers are counted, not removed. For rain and UV the IQR rule is not
meaningful (the quartiles sit at or near zero).

![Distributions](figures/distributions.svg)

## 3. Daily and seasonal patterns

| Mean | Winter | Pre-monsoon | Monsoon | Post-monsoon |
|---|---|---|---|---|
| Temperature °C | 20.9 | 28.8 | 30.4 | 27.9 |
| Humidity % | 54 | 64 | 78 | 62 |
| Wind m/s | 3.3 | 4.8 | 5.2 | 3.3 |
| US AQI | 106 | 77 | 79 | 95 |
| UV index (all hours) | 1.1 | 2.2 | 1.7 | 1.4 |
| PM2.5 µg/m³ | 36.7 | 22.2 | 24.1 | 31.5 |

Seasons: winter Dec-Feb, pre-monsoon Mar-May, monsoon Jun-Sep, post-monsoon
Oct-Nov. In local time, temperature peaks at 13:00 (31.9 °C) and is lowest at
06:00; humidity peaks at 05:00; wind at 17:00; UV at 12:00. Mean AQI varies
little over the day (87 to 94). Two years cannot establish a long-term trend.

![Monthly](figures/monthly_climatology.svg)
![Daily](figures/diurnal_cycle.svg)

## 4. Rainfall

- Wet hours (0.1 mm or more): 5.0% overall, 13.7% in the monsoon, under 0.8%
  otherwise. This is a strongly imbalanced problem: predicting "dry" always is
  about 95% accurate, so accuracy is not a useful score.
- Intensity of the 879 wet hours: 767 under 1 mm, 81 from 1 to 2.5, 26 from
  2.5 to 7.6, and 5 of 7.6 or more.
- 50 of 732 days reach 1 mm.

### Is the 2026 monsoon really weak? (uses test-year rainfall)

ERA5 July-September totals: 166 mm (2024), 140 mm (2025), 20 mm (2026). Other
products agree for 2026: `best_match` 53, `gfs_seamless` 38, `ecmwf_ifs025`
22 mm. Independently, the Pakistan Meteorological Department figure reported by
[The Nation](https://www.nation.com.pk/30-Sep-2026/pakistan-s-2026-monsoon-rainfall-falls-19-3-percent-normal)
puts Karachi's 2026 monsoon **92% below normal**. The weak season is real.
Raw responses are in mm and match the CSV.

### ERA5 understates downpours

| Event | Reported gauges | ERA5 |
|---|---|---|
| 2 April 2026 | 38.7 mm city, 97.4 mm Nazimabad ([Pakistan Today](https://www.pakistantoday.com.pk/2026/04/03/karachi-records-highest-april-rainfall-in-41-years-after-heavy-downpour)) | 6.6 mm |
| 19-20 August 2025 | about 150-180 mm at several stations in 24 h (news reports citing PMD, seen as search summaries, e.g. [Dawn](https://www.dawn.com/news/1931859)) | 15.6 + 12.1 mm over two days |

This compares a ~25 km grid average with point gauges over slightly different
windows, but the difference is several-fold. A model trained on ERA5 predicts
ERA5 rain, **not** flooding rain. No values were altered.

![Monthly rain](figures/rain_monthly_totals.svg)

## 5. Wind direction (circular)

Over hours with at least 1.5 m/s, the mean direction is 271° with resultant
length 0.52. By season: monsoon 250° (steadiness 0.86), pre-monsoon 267°
(0.81), winter 19° (0.39), post-monsoon 302° (0.45).

![Wind rose](figures/wind_rose.svg)

## 6. Correlation

![Correlation](figures/correlation.svg)

Strongest pairs: US AQI and PM2.5 0.74; NO2 and CO 0.74; humidity and ozone
-0.70; ozone and UV 0.59. US AQI falls with wind speed (-0.36), temperature
(-0.37) and humidity (-0.29), and is nearly unrelated to same-hour rain (-0.03).
These are correlations between model fields, not proof of cause, and much is
shared season and time of day.

## 7. Autocorrelation and lags

| Lag | 1 h | 6 h | 12 h | 24 h | 72 h |
|---|---|---|---|---|---|
| Temperature | 0.97 | 0.61 | 0.33 | 0.97 | 0.95 |
| Humidity | 0.97 | 0.46 | 0.05 | 0.87 | 0.76 |
| Precipitation | 0.77 | 0.29 | 0.28 | 0.24 | 0.01 |
| Wind speed | 0.97 | 0.66 | 0.48 | 0.66 | 0.40 |
| US AQI | 0.99 | 0.90 | 0.84 | 0.73 | 0.48 |
| UV index | 0.93 | -0.21 | -0.40 | 0.97 | 0.96 |

PM2.5 twelve hours earlier correlates more with current AQI (0.84) than current
PM2.5 does (0.74), as expected for a trailing average.

![Autocorrelation](figures/autocorrelation.svg)

## 8. AQI and pollutants

In January 2025, `us_aqi` equalled the largest pollutant sub-index in all 744
hours; PM2.5 led in 723 and ozone in 21. The PM2.5 sub-index tracked a trailing
24 h PM2.5 mean (mean difference 1.3 points), which Open-Meteo's documentation
does not state. PM10 matters less (correlation 0.22).

![AQI and PM2.5](figures/aqi_vs_pm25.svg)
