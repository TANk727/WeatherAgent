# AgentWeather

Automated weather and air-quality forecasting for Karachi, Pakistan.
Submission deadline: 5 January 2027. Current phase: 3D (scheduled ingestion, see
`docs/AUTOMATION_SETUP.md` and `docs/PROJECT_STATUS.md`). No other feature groups, feature
engineering, model training, agents or dashboard without approval.

## Commands (PowerShell, from the repository root)

    .\.venv\Scripts\Activate.ps1
    python -m unittest discover -s tests          # offline
    python scripts/check_data_sources.py          # live, small samples
    python scripts/backfill_history.py            # history, resumable
    python scripts/measure_forecast_gap.py        # ERA5 vs archived forecasts
    python scripts/run_eda.py                     # offline validation and EDA
    python scripts/ingest_live.py --dry-run       # current readings, no storage
    python scripts/refresh_history.py --dry-run   # compare recent ERA5 and CAMS
    $env:RUN_LIVE_TESTS = "1"; python -m unittest tests.test_live_data_sources

Python 3.13, standard library only so far. On this Windows machine, HTTPS to
some hosts needs `$env:CA_BUNDLE_FILE` set to Git's
`C:\Program Files\Git\usr\ssl\certs\ca-bundle.crt`.

## Layout

- `src/config.py`: settings and redaction. `src/{data,forecasting,agents}/`
- `scripts/`, `tests/`, `docs/DATA_FEASIBILITY.md` (source facts and limits)
- `data/raw`, `data/processed`, `models/`

## Rules

- Ask before installing dependencies; install only into `.venv`.
- Never print, log or commit credentials, or URLs that contain them.
  `.env` stays untracked. Never ask for secrets in chat.
- Ask before any billable request or paid subscription. One Call 4.0 calls
  happen only with `--include-onecall`.
- Approved sources: OpenWeather and AQICN; OpenAQ is supplementary only.
  OpenWeather current pollution is approved for Karachi, labelled modelled, on
  its own 1-5 scale. Open-Meteo is approved as a supplementary, free, non-commercial
  source for training and inference. Do not add or substitute a source without approval.
- Never fabricate, interpolate silently, or backfill records that a provider
  did not return. Keep measured, modelled and forecast data labelled apart.
- AQI scales (OpenWeather 1-5, US EPA 0-500) are not convertible by multiplying.
- Forecast horizon is 1-24 hours only.
- 2026 is a retrospective test period (already inspected): no model or feature
  selection on it, and do not describe it as unseen.
- A time buffer between splits does not handle publication delays; filter each
  feature on when it was available.
- Connect to Hopsworks only through `src/feature_store/connection.py`, which
  forces TLS verification. Every Hopsworks insert must pass `WRITE_OPTIONS`
  (Kafka hostname checking is off in the SDK otherwise).
- `gfs_seamless` is a candidate weather input, not the only one; choose per
  metric on chronological validation.
- Offline tests use mocks; live tests stay in `tests/test_live_data_sources.py`.
- Do not commit or push unless asked.
