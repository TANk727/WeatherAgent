# Dashboard

Built 27 December 2026 with Streamlit. Live at
<https://10pearlsweatheragent.streamlit.app/>. Read only:
it reads one public file (the snapshot), runs no model, writes nothing and needs
no key.

    python -m pip install -r dashboard/requirements.txt -c constraints.txt
    python -m streamlit run dashboard/app.py

To see unpublished data, read Hopsworks directly with the keys in `.env`:

    $env:DASHBOARD_SOURCE = "hopsworks"

`DASHBOARD_SOURCE` can also be the path of a file made by
`python scripts/dashboard_snapshot.py snapshot.json`.

| Page | Shows |
|---|---|
| Forecast | Six forecasts for 24 hours, active alerts, SHAP, table, report |
| Agents | Each step's state, forecast runs, alerts issued, LLM calls, drift checks |
| Models | Live scores, 2026 retrospective scores, SHAP |
| Climate | Charts of 2024 and 2025 from `climate.json` (`scripts/climate_json.py`) |

One Streamlit Custom Component draws the four pages: `dashboard/ui/payload.py`
decides what is shown, `dashboard/ui/web/` draws it, with no build step. Fonts
are served from `dashboard/static/`.

- Data is kept for 5 minutes. Reading Hopsworks directly takes about 20 seconds.
- A part that cannot be read is named, or shown with the time it was last read.
- A forecast older than 3 hours is marked as old, and the page then says that
  alerts have not been checked instead of "no alert is active".
- Rain is labelled experimental and never appears as an alert.
- Alerts come from the newest saved agent state, up to 24 hours old when nothing
  changed. Expired alerts are hidden.
- An alert keeps the values of the run that recorded it. The page shows when
  that was and what the latest forecast says for the rest of the alert.
- SHAP is the overall result; a single forecast is explained only by
  `scripts/explain_champions.py --live`.

## The snapshot

`src/dashboard/snapshot.py` reads the five agent tables and keeps only what the
pages show: the newest forecast, alerts and report, the newest 100 LLM calls,
drift results and live scores. **It is public**, prompts and responses included;
they hold only forecast and alert text. Provider error messages are left out,
and known secret values are redacted.

After each stored hourly run, `forecast.yml` builds it and hands it to a separate
`publish` job, which replaces the one-commit branch `dashboard-data`. Only that
job may write to the repository; it runs no project code and gets no secrets. A
failed snapshot does not fail the agents, and the last published file stays.

It is off unless the repository variable `DASHBOARD_PUBLISH` is `enabled`.
Deleting the variable stops updates; deleting the branch removes the file.
First published 27 December 2026, 17:39 UTC.

## Why there is no key online

Hopsworks has no read-only key: the `FEATURESTORE` scope covers reading and
writing (docs read 27 December). A second account as "Data scientist" could not
change the feature groups but could still create other things.

## Hosting

Streamlit Community Cloud since 27 December 2026: `dashboard/app.py` from `main`,
Python 3.13, no secrets. A push to `main` updates the site. Checked that day
without signing in: all four pages on desktop, the forecast page at phone size,
and the next hourly forecast arriving by itself. `.devcontainer/` came with the
deploy and only affects GitHub Codespaces.
