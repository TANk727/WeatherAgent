"""Regression on the GFS forecast and calendar, with seasonal ARMA errors.

One hourly series per target, fitted by statsmodels SARIMAX. There is no
differencing, so a forecast k steps past the newest observation is the
regression at the target hour plus the error state carried forward k steps.
One filter pass therefore serves every issue time: no refitting.

The newest observation at issue time T is T minus the label delay, so the
forecast for T+h is delay + h steps ahead.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd


FORECASTS = ("temperature_c", "relative_humidity_pct", "precipitation_mm",
             "wind_speed_ms", "wind_u_ms", "wind_v_ms")
CALENDAR = ("const", "hour_sin", "hour_cos", "hour2_sin", "hour2_cos",
            "year_sin", "year_cos")
# GFS columns used by each series, on top of the calendar.
EXOG = {
    "temperature_c": ("temperature_c",),
    "relative_humidity_pct": ("relative_humidity_pct", "temperature_c"),
    "precipitation_mm": ("precipitation_mm",),
    "wind_speed_ms": ("wind_speed_ms", "wind_u_ms", "wind_v_ms"),
    "wind_u_ms": ("wind_u_ms",),
    "wind_v_ms": ("wind_v_ms",),
    "us_aqi": FORECASTS[:2] + FORECASTS[3:],
    "uv_index": ("temperature_c", "relative_humidity_pct", "precipitation_mm"),
}
BOUNDS = {"relative_humidity_pct": (0, 100), "precipitation_mm": (0, None),
          "wind_speed_ms": (0, None), "us_aqi": (0, None), "uv_index": (0, None)}
FALLBACK = ((1, 0, 0), (0, 0, 0, 0))


def exog(forecast: pd.DataFrame, times: pd.DatetimeIndex, name: str) -> pd.DataFrame:
    """Calendar terms and the fc_* columns of `forecast`, row for row with `times`."""
    hour = 2 * np.pi * times.hour.to_numpy() / 24
    year = 2 * np.pi * times.dayofyear.to_numpy() / 365.25
    values = [np.ones(len(times)), np.sin(hour), np.cos(hour), np.sin(2 * hour),
              np.cos(2 * hour), np.sin(year), np.cos(year)]
    columns = dict(zip(CALENDAR, values))
    for short in EXOG[name]:
        columns[short] = forecast[f"fc_{short}"].to_numpy("float64")
    return pd.DataFrame(columns, index=times)


def scaling(x: pd.DataFrame) -> dict:
    """Centre and scale of the GFS columns, from training rows only."""
    out = {}
    for name in x.columns.difference(CALENDAR):
        std = float(x[name].std())
        out[name] = (float(x[name].mean()), std if std > 0 else 1.0)
    return out


def scale(x: pd.DataFrame, factors: dict) -> np.ndarray:
    x = x.copy()
    for name, (mean, std) in factors.items():
        x[name] = (x[name] - mean) / std
    return x.to_numpy("float64")


def _model(y: np.ndarray, x: np.ndarray, order, seasonal):
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    # An hour without exogenous values is treated as unobserved.
    gap = np.isnan(x).any(axis=1)
    return SARIMAX(np.where(gap, np.nan, y), exog=np.where(gap[:, None], 0.0, x),
                   order=order, seasonal_order=seasonal, trend="n")


def _try(model, **kwargs):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # convergence is reported from mle_retvals
        result = model.fit(disp=False, low_memory=True, cov_type="none", **kwargs)
    return result, bool(result.mle_retvals.get("converged"))


def fit(y: np.ndarray, x: pd.DataFrame, order, seasonal, maxiter: int = 200,
        start_params=None) -> dict:
    """Fit on a training series. Returns everything needed to forecast.

    If it does not converge it is restarted once; if that fails too, the
    FALLBACK order is used, and the result says so.
    """
    factors = scaling(x)
    values = scale(x, factors)
    used, note = (tuple(order), tuple(seasonal)), "converged"
    model = _model(y, values, *used)
    result, ok = _try(model, maxiter=maxiter, start_params=start_params)
    if not ok:
        result, ok = _try(model, maxiter=maxiter, start_params=result.params)
        note = "converged after restart"
    if not ok:
        used, note = FALLBACK, "fallback order"
        result, ok = _try(_model(y, values, *used), maxiter=maxiter)
        if not ok:
            note = "fallback order, NOT converged"
    return {"order": used[0], "seasonal_order": used[1], "columns": list(x.columns),
            "scaling": factors, "params": [float(p) for p in result.params],
            "aic": float(result.aic), "status": note}


def forecast(meta: dict, y: np.ndarray, x_history: pd.DataFrame, newest: np.ndarray,
             x_future: pd.DataFrame, steps: np.ndarray) -> np.ndarray:
    """Forecast `steps[i]` hours after observation number `newest[i]` of `y`.

    Only observations up to `newest[i]` are used. `x_future` holds, row for row,
    the exogenous values available at issue time for the target hour.
    """
    if (newest < 0).any() or (newest >= len(y)).any() or (steps < 1).any():
        raise ValueError("forecast origin outside the series")
    model = _model(y, scale(x_history, meta["scaling"]),
                   tuple(meta["order"]), tuple(meta["seasonal_order"]))
    params = np.asarray(meta["params"])
    result = model.filter(params, cov_type="none")
    state = result.filter_results.predicted_state
    transition = np.asarray(model.ssm["transition"])
    weights = np.asarray(model.ssm["design"]).reshape(1, -1).copy()
    beta = params[:len(meta["columns"])]
    out = scale(x_future[meta["columns"]], meta["scaling"]) @ beta
    for step in range(1, int(steps.max()) + 1):
        rows = np.flatnonzero(steps == step)
        if len(rows):
            out[rows] += (weights @ state[:, newest[rows] + 1]).ravel()
        weights = weights @ transition
    return out


def clip(name: str, values: np.ndarray) -> np.ndarray:
    low, high = BOUNDS.get(name, (None, None))
    return values if low is None and high is None else np.clip(values, low, high)


