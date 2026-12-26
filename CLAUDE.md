# AgentWeather

Weather and air-quality forecasting for Karachi, Pakistan.
Submission deadline: 5 January 2027.

## Start here

Read the `RESUME HERE` section of `docs/PROJECT_STATUS.md`. Open
`docs/SNAPSHOT.md` to locate code, then read only the files and sections the
task needs. Do not load other docs up front.

No new feature groups, model training, agents or dashboard without approval.

## Environment (PowerShell, repository root)

    .\.venv\Scripts\Activate.ps1
    python -m unittest discover -s tests          # offline

Python 3.13. On this Windows machine, HTTPS to some hosts needs
`$env:CA_BUNDLE_FILE` set to Git's
`C:\Program Files\Git\usr\ssl\certs\ca-bundle.crt`.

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
- Do not commit or push unless asked. A push to `main` changes what the
  scheduled workflows run.
