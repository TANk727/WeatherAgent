"""Open-Meteo endpoints and the units each response must declare.

Free tier: non-commercial use, CC BY 4.0. No API key.
"""

WEATHER_UNITS = {
    "temperature_2m": "\u00b0C",
    "relative_humidity_2m": "%",
    "precipitation": "mm",
    "wind_speed_10m": "m/s",
    "wind_direction_10m": "\u00b0",
}
AIR_UNITS = {
    "us_aqi": "USAQI",
    "uv_index": "",
    **{
        name: "\u03bcg/m\u00b3"
        for name in (
            "pm2_5", "pm10", "nitrogen_dioxide", "sulphur_dioxide",
            "carbon_monoxide", "ozone",
        )
    },
}
PREVIOUS_RUN_UNITS = {
    f"{name}_previous_day1": WEATHER_UNITS[name]
    for name in ("temperature_2m", "wind_speed_10m", "precipitation")
}
# name -> (url, expected units, extra query parameters)
OPEN_METEO = {
    "era5_reanalysis": (
        "https://archive-api.open-meteo.com/v1/archive",
        WEATHER_UNITS,
        {"models": "era5", "wind_speed_unit": "ms"},
    ),
    "historical_forecast": (
        "https://historical-forecast-api.open-meteo.com/v1/forecast",
        WEATHER_UNITS,
        {"wind_speed_unit": "ms"},
    ),
    "previous_run_day1": (
        "https://previous-runs-api.open-meteo.com/v1/forecast",
        PREVIOUS_RUN_UNITS,
        {"wind_speed_unit": "ms"},
    ),
    "cams_air_quality": (
        "https://air-quality-api.open-meteo.com/v1/air-quality",
        AIR_UNITS,
        {"domains": "cams_global"},
    ),
}

# Archived forecasts at fixed lead times, one pinned model per entry.
# A plain name is the latest run; "_previous_dayN" was issued N*24 h earlier.
FORECAST_MODELS = ("best_match", "gfs_seamless", "ecmwf_ifs025")
LEAD_DAYS = (0, 1, 2, 3)


def lead_name(variable: str, lead: int) -> str:
    return f"{variable}_previous_day{lead}" if lead else variable


LEAD_UNITS = {
    lead_name(name, lead): unit
    for lead in LEAD_DAYS
    for name, unit in WEATHER_UNITS.items()
}
FORECAST_ARCHIVES = {
    f"forecast_{model}": (
        "https://previous-runs-api.open-meteo.com/v1/forecast",
        LEAD_UNITS,
        {"wind_speed_unit": "ms", "models": model},
    )
    for model in FORECAST_MODELS
}
