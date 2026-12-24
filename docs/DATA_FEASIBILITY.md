# Data Source Feasibility (Phase 1)

Researched and run on 25 December 2026. City: Karachi (24.8607, 67.0011).
Submission deadline: 5 January 2027.

**Status: partly verified.** With real credentials, OpenWeather current weather
and current air pollution work. Section 10
(supplementary investigation) updates and partly **corrects** sections 1 and 4. **OpenWeather pollution history failed with
HTTP 504**, so no historical record has been retrieved. AQICN has no live
Karachi station. "Documented" means taken from the provider's own pages.

## 1. Live results (25 December 2026, about 01:30 Karachi time)

| Request | Result |
|---|---|
| OpenWeather current weather | **OK**: 12.07 C, humidity 22%, wind 1.54 m/s with direction. No `rain.1h` or UV field in the response |
| OpenWeather current air pollution (one-off probe) | **OK**: AQI 3 (1-5 scale), PM2.5 21.9, PM10 53.6, NO2 0.58, SO2 4.09, CO 193.01, O3 126.85 (µg/m³, modelled) |
| OpenWeather pollution history, 30d / 365d / 730d | **Failed**: `HTTP 504` after about 40 s |
| Same, 2-hour window (30d) | **Failed**: `HTTP 504` |
| Same, London coordinates (control) | **Failed**: `HTTP 504` |
| AQICN geo feed for Karachi | Returned *SAC ISRO Bopal, Ahmedabad, India*, 590 km away, 4 h old. Rejected as `NO_DATA` |
| AQICN station search `karachi` | Only one Karachi station: US Consulate (`@11790`) |
| AQICN stations in bounds 24.6,66.7 to 25.2,67.5 | None |
| AQICN `@11790` feed | AQI 161 dated **4 March 2025**: stale, and the API returns it without any warning |
| One Call 4.0 | Not called (no subscription) |
| OpenAQ | Not called (no key) |

The 504s also occurred for London, so they are not specific to Karachi. The
cause is unknown: it may be a temporary provider fault or an account
restriction. Retry later before relying on this endpoint.

Earlier requests with dummy keys returned 401 (OpenWeather, One Call, OpenAQ)
and `Invalid key` (AQICN). One Call's 401 says it needs a separate subscription.

Re-run with `python scripts/check_data_sources.py`.

## 2. Endpoints

| Source | Endpoint | Auth |
|---|---|---|
| OpenWeather current | `GET https://api.openweathermap.org/data/2.5/weather` | `appid` query |
| OpenWeather One Call 4.0 hourly | `GET https://api.openweathermap.org/data/4.0/onecall/timeline/1h` (`start` = Unix time) | `appid`, separate subscription |
| OpenWeather pollution history | `GET https://api.openweathermap.org/data/2.5/air_pollution/history` (`start`, `end`) | `appid` query |
| AQICN live | `GET https://api.waqi.info/feed/geo:{lat};{lon}/` | `token` query |
| OpenAQ (supplementary) | `GET https://api.openaq.org/v3/locations`, `/v3/sensors/{id}/hours` | `X-API-Key` header |

The AQICN paths come from its JSON API page; the `api.waqi.info` host from the
example on its API overview page.

## 3. Historical availability by metric (documented, not yet verified)

"30d / 1y / 2y" means how far back a record should be obtainable.

| Metric | Source | 30d | 1y | 2y | Nature of data |
|---|---|---|---|---|---|
| Temperature (C with `units=metric`) | One Call 4.0 | yes | yes | yes | Provider model; docs do not say observed or reanalysis |
| Humidity | One Call 4.0 | yes | yes | yes | Same |
| Precipitation (`rain.1h`, mm/h) | One Call 4.0 | yes | yes | yes | Same; field only "where available" |
| Wind speed (m/s), direction | One Call 4.0 | yes | yes | yes | Same |
| **UV index** | One Call 4.0 | 5 days back only | **no** | **no** | Migration guide: historical UV limited to 5 days |
| PM2.5, PM10, NO2, SO2, CO, O3 (µg/m³) | OpenWeather pollution | yes | yes | yes | Modelled; from 27 Nov 2020 |
| AQI 1-5 | OpenWeather pollution | yes | yes | yes | Provider index on modelled values |
| AQI and pollutant sub-indices, live | AQICN | no | no | no | Station measurement; API has no history |
| Daily averages | AQICN data platform | unverified | unverified | unverified | Manual download; station coverage for Karachi unchecked |
| Hourly observations | OpenAQ | unverified | unverified | unverified | Measurements; needs a key to check |

Forecasts are a third category, never to be stored as observations: One Call
hourly (48 h ahead), OpenWeather pollution forecast (4 days), AQICN daily
forecast (includes a UV forecast).

## 4. Karachi station data from AQICN (corrected)

The first version of this section said AQICN had no live Karachi station. That
was wrong: the name search and the old `/map/bounds` call omit citizen sensors.
They are reachable as `/feed/A<id>/` and through `/v2/map/bounds?networks=all`
(see section 10).

Still true: the US Consulate station has been silent since 4 March 2025, and
the geo feed substituted a station in India. Request a known station ID and
check its distance and age every time.

OpenWeather current air pollution is **approved** as the Karachi live value,
labelled *modelled*, on its original 1-5 scale.

## 5. AQI scales

| Scale | Range | Used by |
|---|---|---|
| OpenWeather index | 1 (Good) to 5 (Very Poor) | OpenWeather pollution |
| US EPA AQI | 0 to 500 | AQICN (`aqi` and `iaqi.*.v`) |

They are not convertible by multiplication: they use different breakpoints and
categories. AQICN `iaqi` values are sub-indices, **not** µg/m³, so they cannot
be mixed with OpenWeather concentrations.

If one common scale is needed, compute US EPA AQI from OpenWeather
concentrations using the official breakpoint tables, averaging periods and unit
conversions for gases, label it "derived from modelled data", and keep the raw
values. This is not implemented.

## 6. API calls for two years of hourly data

730 days x 24 = 17,520 hours.

| Source | Calculation | Calls |
|---|---|---|
| One Call 4.0 hourly | 17,520 / 20 records | **876** |
| OpenWeather pollution history | 30-day windows (assumed; max range undocumented) | about **25** |
| OpenAQ, per sensor | 1,000 per page (assumed maximum) | about 18 |
| AQICN | no history | 0 |

Ongoing hourly collection (current weather, current pollution, AQICN) is about
72 calls per day.

## 7. Pricing and licensing

**OpenWeather** ([pricing](https://openweathermap.org/price))
- Current weather and Air Pollution are in the free tier: 60 calls/min,
  1,000,000 calls/month.
- One Call: separate subscription, **payment details required**, 1,000 free
  calls/day, then US$0.0015 per call. The default daily cap is 2,000, which can
  be billed. **Set the cap to 1,000** in the Billing plans tab before any call.
- Self-service data is under ODbL. Public display needs visible attribution,
  e.g. "Weather data © OpenWeather" linked to openweathermap.org. Share-alike
  may apply to a publicly available derived database.

**AQICN** ([terms](https://aqicn.org/api/tos/), [API page](https://aqicn.org/api/))
- No sale and no use in paid applications or services.
- "The data can not be redistributed as cached or archived data." This affects
  storing AQICN readings and re-serving them from a dashboard. Show live values
  only, or ask the WAQI team for permission.
- Attribution to WAQI and the originating EPA is mandatory.
- For-profit public use needs agreement; non-profit public use needs prior
  email notice.
- The data platform terms add that observational data "can not be used for any
  official comparison, ranking, report or data analysis", and that analyses must
  say the data are not fully verified. **Ask WAQI whether an academic or
  portfolio project is permitted before training on it.**
- Quota is stated inconsistently (1,000/s on the API page, 1,000/min in an old
  terms copy). Either is far above our need.

**OpenAQ** ([terms](https://docs.openaq.org/about/terms))
- Free: 60/min, 2,000/hour. Attribution to OpenAQ required. Each underlying
  provider has its own licence.

Terms can change; this is a summary, not legal advice.

## 8. Recommended backfill strategy (not executed)

1. Retry pollution history. If 504 persists over a day or two, raise it with
   OpenWeather support. No pollution backfill is possible until it answers.
2. Decide about One Call. If approved: subscribe, set the daily cap to 1,000,
   run `--include-onecall` (3 calls), and confirm the 2-year sample is returned.
3. Backfill weather: 876 calls in one day, leaving 124 spare. Follow the `next`
   link, save each raw response to `data/raw/`, resume from the last saved
   timestamp, and stop on the first 429. Retries count against the allowance,
   so splitting over two days is safer.
4. Backfill pollution in 30-day windows after checking that a window returns
   every hour. Record gaps; do not interpolate or invent records.
5. Treat UV as unavailable historically: exclude it from training features, or
   start collecting it hourly now and accept a short history.
6. Use OpenWeather modelled pollution as the training target and say so
   clearly. Use station observations only as a sanity check, if any exist.

## 9. Open items

- OpenWeather pollution history still returns 504 (one approved retry).
- Open-Meteo is approved; see `HISTORICAL_DATA.md` for the backfill.
- One Call stays off, so there is no OpenWeather historical weather.
- Open-Meteo's free tier is for non-commercial use: confirm the project fits.
- AQICN permission for storage and analysis.
- OpenAQ values need a free key; only its public page was checked.
- Open-Meteo history is complete by hour; accuracy is not validated.

## 10. Supplementary investigation: Open-Meteo and Karachi stations

Run: `python scripts/check_data_sources.py --supplementary` (25 December 2026).

### Open-Meteo samples (07:00 UTC; every variable 24/24 hours)

| Variable | 15 Dec 2024 | 15 Dec 2025 | 14 Dec 2026 |
|---|---|---|---|
| Temperature C, ERA5 / hist. forecast | 22.9 / 23.8 | 24.5 / 25.5 | 23.7 / 25.0 |
| Humidity %, ERA5 / hist. forecast | 19 / 17 | 38 / 31 | 41 / 29 |
| Precipitation mm, both | 0.0 | 0.0 | 0.0 |
| Wind m/s, ERA5 / hist. forecast | 1.63 / 1.50 | 3.61 / 1.81 | 2.33 / 2.17 |
| Wind direction, ERA5 / hist. forecast | 45 / 37 | 73 / 66 | 113 / 119 |
| US AQI (CAMS) | 82 | 150 | 97 |
| UV index (CAMS) | 4.7 | 4.5 | 5.6 |
| PM2.5 / PM10 µg/m³ | 17.6 / 18.4 | 49.9 / 56.0 | 20.8 / 31.7 |
| NO2 / SO2 µg/m³ | 11.4 / 23.4 | 13.4 / 23.3 | 15.9 / 35.2 |
| CO / O3 µg/m³ | 825 / 121 | 1046 / 130 | 725 / 110 |

Previous-run (1 day ahead) temperature was 24.1, 25.6 and 24.7 C. ERA5 had no
values yet for 23 December 2026 (published with about 5 days' delay). Only dry
days were sampled, so precipitation skill is untested.

| Product | Data type | Resolution | Start (documented) |
|---|---|---|---|
| ERA5 archive | Reanalysis | hourly, ~25 km | 1940 |
| Historical Forecast | Archived forecasts, first hours of each run stitched | hourly, model dependent | about 2021-2022 |
| Previous Runs | Archived forecasts at fixed lead time | hourly | mostly January 2024 |
| Air Quality (CAMS global) | Modelled forecasts, **not** observations or reanalysis | 3-hourly native, served hourly, ~45 km | August 2022 |

The documentation says UV is limited to recent past days, but the request for
December 2024 returned values. Recheck over a longer range before relying on
it. The averaging periods behind `us_aqi` were not stated on the page read.

Terms: free for non-commercial use, under 10,000 calls/day (long ranges count
as several calls), CC BY 4.0. Credit "Weather data by Open-Meteo.com" with a
link, plus Copernicus and CAMS.

### Stations (measured, low-cost sensors, unvalidated)

| Station | Distance | Latest | Verdict |
|---|---|---|---|
| OpenAQ 6346773 Tariq Road C KHI (24.8686, 67.0596; Hawanama, AirVisual, PM2.5 µg/m³, CC BY 4.0) | 6 km | 24 Dec 20:00 UTC | Current. History only from 12 May 2026. No values retrieved (no key) |
| AQICN A545356 Urban Unit (24.8641, 67.0709) | 7 km | 23 Dec 06:13 UTC | **Rejected: stale.** PM2.5 sub-index 176 is old |
| AQICN A544699 Urban Resource Center (24.868, 67.0818) | 8 km | 17 Dec 07:46 UTC | **Rejected: stale** |
| AQICN A401143 University of Karachi (24.9358, 67.1141; found in the search, not requested) | 14 km | 24 Dec 21:31 UTC | Current: US AQI 162; PM2.5 and PM10 sub-indices |

The AQICN feed gives no history for these.

### Recommended training and inference strategy

1. **Target:** CAMS `us_aqi` and concentrations from Open-Meteo for both
   training and inference, labelled modelled. One provider, one scale.
2. **Keep separate:** OpenWeather 1-5 and AQICN values are shown beside the
   forecast with their own labels. They are never features or targets.
3. **Weather features:** train on forecasts, not ERA5, because inference only
   has forecasts. Use Previous Runs matching each lead time, pin one model, and
   use the same model live. Keep ERA5 for exploration.
4. **Leakage:** at forecast time T, use pollution and weather observed up to T,
   and only forecasts issued at or before T. Historical Forecast values are
   near-analysis and must not stand in for future forecasts. A `us_aqi` input
   may only use hours up to T. Split train/validation/test by date.
5. **Window:** start in January 2024, where Previous Runs coverage begins for
   most models (about three years).
6. Skill measured this way is agreement with CAMS, not with real air. Compare
   with station readings as a separate sanity check only.

### Attribution and type summary

Measured: OpenAQ and AQICN sensors. Reanalysis: ERA5. Modelled: CAMS,
OpenWeather pollution. Archived forecasts: Historical Forecast, Previous Runs.
