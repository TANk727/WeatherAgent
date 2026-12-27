# SHAP explanations

Built 27 December 2026 for the unchanged champion bundle `20261226T1900Z`.
Nothing was trained.

    python -m pip install -r requirements-explain.txt -c constraints.txt
    python scripts/explain_champions.py          # overall, about 7 minutes
    python scripts/explain_champions.py --live   # the current forecast, under a minute

![What each champion model uses most](figures/shap_importance.svg)

## What the models use

Average effect on the forecast (mean absolute SHAP value), largest three groups.
All groups and models: `explanations.json`.

| Model | Largest | Second | Third |
|---|---|---|---|
| `temperature_c` | GFS forecast: temperature, 3.3 | Hour of day, 0.6 | GFS forecast: wind, 0.23 |
| `rain_occurrence` | Recent GFS: temperature, 0.017 | Recent GFS: humidity, 0.017 | GFS forecast: rain, 0.017 |
| `uv_index` | Hour of day, 1.9 | Recent CAMS: UV, 0.19 | Time of year, 0.13 |
| `relative_humidity_pct` | GFS forecast: humidity, 7.6 | Hour of day, 5.1 | Recent GFS: humidity, 3.4 |
| `precipitation_mm` | Recent GFS: wind, 0.014 | Recent CAMS: gases, 0.0067 | Time of year, 0.0065 |
| `wind_speed_ms` | GFS forecast: wind, 1.1 | Recent GFS: wind, 0.31 | Hour of day, 0.23 |
| `wind_u_ms` | GFS forecast: wind, 1.9 | Recent GFS: wind, 0.45 | Hour of day, 0.25 |
| `wind_v_ms` | GFS forecast: wind, 0.9 | Hour of day, 0.51 | Recent GFS: wind, 0.29 |
| `us_aqi` | Recent CAMS: particles, 5.6 | Recent GFS: wind, 5 | Recent CAMS: gases, 2.5 |

The temperature, humidity and wind models lean mostly on the matching GFS forecast.
UV follows the hour of day. AQI leans on recent particle levels and wind.

## Method

- **Random forests:** exact tree SHAP per column, summed into groups.
- **LSTMs:** SHAP values of input groups, estimated with 20 permutations (10 for
  the overall run). A switched-off group takes its values from 24 past cases
  (`config/explain_background.npz`). All 48 hours of an input switch together, so
  this does not show *which* past hour mattered.
- **Check:** base + contributions must equal the forecast before limits are
  applied, or the run stops.
- **Overall run:** 39 issue times from 2026, covering every hour of the day.

"Recent GFS" is the earlier GFS forecast for the past hours, not observations.
"Recent CAMS" is at least 24 hours old, as at forecast time.

## Limits

- It shows what a model used, not what causes the weather, and says nothing about
  accuracy. The models were also trained on the period explained.
- Inputs that move together share credit, so close ranks mean little.
- The two families have different base values, so compare within a model.
- Wind direction has no model of its own: see its components, `wind_u_ms` and
  `wind_v_ms`.
- Rain models are experimental. Their effects are tiny because the cases are
  almost all dry, and the rainfall amount model failed its quality check.
