# Dashboard

Built 27 December 2026 with Streamlit. Runs locally, not online yet. Read only:
it reads Hopsworks, runs no model and writes nothing.

    python -m pip install -r dashboard/requirements.txt -c constraints.txt
    python -m streamlit run dashboard/app.py

It needs `HOPSWORKS_API_KEY` and `HOPSWORKS_PROJECT`, from `.env`.

| Page | Shows |
|---|---|
| Forecast | Active alerts, six forecasts for 24 hours, table, report |
| Agent activity | Alerts issued, LLM calls with failures, prompts and responses, forecast runs |
| Models and drift | Live scores, 2026 scores, SHAP, drift checks |
| Karachi's climate | Figures from `EDA_REPORT.md` |

- The first load takes about 20 seconds; the data is then kept for 10 minutes.
- A table that cannot be read is named. The last good read is shown if this
  server has one.
- A forecast older than 3 hours is marked as old.
- Rain is labelled experimental and never appears as an alert.
- Alerts come from the newest saved agent state, up to 24 hours old when nothing
  changed. Expired alerts are hidden.
- SHAP is the overall result; a single forecast is explained only by
  `scripts/explain_champions.py --live`.

## Putting it online

Streamlit Community Cloud is the candidate; not tried. Hugging Face needs a paid
plan for this kind of app (docs read 27 December). It would need the two
Hopsworks values as app secrets, entered by the owner. That key can also write,
so check whether a read-only one can be made first. LLM prompts and responses
would become public; they hold only forecast text.
