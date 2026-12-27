# Alignment with the project brief

Brief: "AgentWeather", 10Pearls SHINE Internship, Cohort 10 (2026). Checked 27
December 2026. The brief takes priority over earlier suggestions in these docs.

| Requirement | State | Gap |
|---|---|---|
| Six metrics, 24 h ahead; MAE, RMSE, R2 | Done | Rain amount has no skill |
| Hourly fetch, raw data in Hopsworks | Done | |
| One fused record per timestamp | Partial | Model features join GFS and CAMS; raw rows stay one per provider, and OpenWeather readings feed no model |
| Imputation with a documented strategy | Partial | Done per model (LSTM: training mean plus flags; forest: missing passed through) but not written up as one strategy |
| Features stored hourly | Partial | Uploaded in 24 h batches to limit jobs |
| Backfill, shifted targets | Done | |
| Daily training from the Feature Store | Done | First cloud run succeeded on 27 December |
| Three model families, daily | Partial | SARIMAX trains on Sundays only |
| Naive baseline (value 24 h ago), scores per metric | Done | Also in every daily run since 27 December |
| Better model replaces the current one | Built, off | `MODEL_PROMOTION` unset; see the replay in `TRAINING.md` |
| Four agents in one LangGraph graph | Done | Running hourly since 27 December |
| State saved between runs in the Feature Store | Done | Restored by the first hourly run |
| Hourly forecast after ingestion | Done | Follows Live ingestion; first real run 27 December 15:21 UTC |
| Forecast uses stored features | Partial | Rebuilt live by the same code |
| Alerts for all six metrics, three audiences | Partial | None for rain; humidity only through the heat index |
| LLM for alerts and report, with fallback | Built, off | Alerts and report, two models then fixed text; needs a Groq key |
| Forecast Ledger in the Feature Store | Done | 192 rows an hour |
| Agent call log: prompt, response, latency, status | Built, off | Filled by the first real call; needs a Groq key |
| Drift log in the Feature Store | Done | Written by the hourly run |
| Data drift and model drift | Built locally | Weak thresholds; no live errors yet |
| Drift alerts the team and starts training | Built, off | Needs `DRIFT_TRAINING`; the team alert is a run warning, no message is sent |
| CI/CD: ingestion hourly, training daily | Done | Training on drift is accepted, never sent |
| EDA per metric | Done | |
| SHAP or LIME | Done | Overall and per forecast (`EXPLANATIONS.md`) |
| Deployed dashboard | Done | Live at <https://10pearlsweatheragent.streamlit.app/>; needs no key, reads a published snapshot (`DASHBOARD.md`); single-forecast SHAP is not on it |
| Final report | Missing | |
