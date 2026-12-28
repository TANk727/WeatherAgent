# Snapshot: architecture and entry points

State and next task are in `PROJECT_STATUS.md`. Details are in the linked docs.

## Data flow

    OpenWeather, AQICN --> scripts/ingest_live.py --> live_modelled_conditions
                                  |
    Open-Meteo archives ----------+--> engineered_issue_features
    (GFS previous runs, CAMS)          engineered_horizon_features (daily batch)

    Open-Meteo ERA5, CAMS --> scripts/refresh_history.py --> *_reference_hourly

    local CSVs --> build_features.py --> run_baselines.py --> train_forest.py

Hopsworks holds offline Hudi groups. Training runs locally on CPU from local
Parquet, not from Hopsworks. The agent graph
(`AGENTS.md`) runs hourly on GitHub Actions; the dashboard (`DASHBOARD.md`) is
on Streamlit Community Cloud.

## Entry points

| Command (`python scripts/...`) | Does | Run by |
|---|---|---|
| `ingest_live.py` (`--dry-run`) | Current readings, then feature catch-up | `.github/workflows/live-ingestion.yml`, hourly |
| `refresh_history.py` (`--dry-run`) | Append ERA5 and CAMS hours | `.github/workflows/daily-history.yml`, daily |
| `ingest_features.py --update` | Upload missing feature hours now | manual |
| `backfill_history.py` | Download history CSVs, resumable | manual |
| `build_features.py` (`--live`) | Local feature Parquet | manual |
| `run_baselines.py` | Baselines and 40-feature subsets | manual |
| `train_forest.py --max-samples 100000` | Random Forests (`requirements-train.txt`) | manual |
| `train_sarimax.py` | SARIMAX, resumes from checkpoints (after `train_forest.py`) | manual |
| `train_lstm.py --threads 4` | LSTM, skips saved fits (after the two above) | manual |
| `compare_models.py` (`--live`) | Comparison, rainfall analysis, live-input check | manual |
| `evaluate_2026.py` | Frozen champions scored on 2026 (`docs/evaluation_freeze.json`) | manual |
| `refit_champions.py` (`--fetch`) | Refit frozen champions into `models/production/` | manual |
| `model_registry.py champions\|sarimax` (`--write`) | Register and verify in the Model Registry | manual |
| `run_agents.py` (`--store`, `--remote`, `--offline`) | Agent graph, dry run by default | `.github/workflows/forecast.yml`, after ingestion |
| `run_forecast.py` (`--store`, `--remote`) | Forecast Agent and ledger only | manual |
| `simulate_agents.py`, `build_drift_reference.py` | Behaviour check; drift reference | manual |
| `explain_champions.py` (`--live`) | SHAP: overall chart and JSON, or the current forecast (`requirements-explain.txt`) | manual |
| `daily_training.py` (`--promote`) | Train, compare with champions, optionally publish | `.github/workflows/daily-training.yml`, after history refresh |
| `forecast_now.py` (`--offline`) | Forecast with the approved champion, verified fallback | manual |
| `replay_promotion.py` | Replay the promotion rule on 2025 | manual |
| `run_eda.py`, `measure_forecast_gap.py` | Offline reports | manual |
| `check_data_sources.py`, `check_hopsworks.py` | Live connectivity checks | manual |

## Code

| Path | Holds |
|---|---|
| `src/config.py` | Settings, secret redaction |
| `src/data/` | Providers (`live.py`, `openmeteo.py`), `validation.py`, `splits.py` (folds, test start) |
| `src/feature_store/` | `connection.py` (TLS), `schemas.py`, `ingestion.py`, `live_store.py` (hourly guard), `engineered.py`, `refresh.py`, `jobs.py` (job retries) |
| `src/forecasting/` | `features.py`, `dataset.py` (targets, masks), `baselines.py`, `selection.py`, `forest.py`, `sarimax.py`, `lstm.py`, `inference.py`, `live_inputs.py`, `registry.py`, `champion.py`, `explain.py` (SHAP) |
| `src/training/` | `data.py` (tables from Hopsworks), `candidates.py`, `promotion.py`, `replay.py`; `config/training_config.json`, `config/promotion_rule.json` |
| `src/agents/` | `graph.py`, `forecast.py`, `store.py`, `ledger_hopsworks.py`, `alerts.py`, `notify.py`, `report.py`, `drift.py`, `scoring.py`, `remote.py`, `llm.py`, `training.py`, `runtime.py`; `config/alert_rules.json`, `config/drift_*.json`, `config/llm_config.json` |
| `dashboard/`, `src/dashboard/` | `app.py` (Streamlit entry), `ui/payload.py` (what the pages show), `ui/web/` (the one Custom Component: HTML, CSS, JS); `data.py` (reads the public snapshot); `snapshot.py` (builds it from Hopsworks) |
| `tests/` | Offline; `test_live_data_sources.py` is the only live one |

## Local files (ignored by Git)

| Path | Holds |
|---|---|
| `data/processed/*.csv` | ERA5, CAMS and forecast history |
| `data/processed/features/` | `issue_features`, `horizon_features`, `targets` Parquet |
| `data/processed/baselines/` | `feature_subsets.json`, `metrics.csv` |
| `data/processed/random_forest/` | `metrics.csv` |
| `models/random_forest/` | Nine models with JSON metadata |
| `data/processed/sarimax/`, `models/sarimax/` | Metrics, checkpoints; eight JSON models |
| `data/processed/lstm/`, `models/lstm/` | Metrics, fold forecasts; models with JSON scalers |

## Documents

| Topic | File in `docs/` |
|---|---|
| Project brief, done and missing | `REQUIREMENTS.md` |
| Agents | `AGENTS.md` |
| Dashboard | `DASHBOARD.md` |
| Sources and limits | `DATA_FEASIBILITY.md`, `DATA_CONTRACT.md` |
| History, EDA, forecast gap | `HISTORICAL_DATA.md`, `EDA_REPORT.md`, `FORECAST_GAP.md` |
| Features, batching, retries | `FEATURE_ENGINEERING.md` |
| Models | `TRAINING.md`, `MODEL_REGISTRY.md`, `INFERENCE.md`, `RETROSPECTIVE_EVALUATION.md`, `MODEL_COMPARISON.md`, `BASELINES.md`, `RANDOM_FOREST.md`, `SARIMAX.md`, `LSTM.md`, `EXPLANATIONS.md` |
| Hopsworks, scheduling | `HOPSWORKS_SETUP.md`, `AUTOMATION_SETUP.md`, `CRON_JOB_SETUP.md` |
