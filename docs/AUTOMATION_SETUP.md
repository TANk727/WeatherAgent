# Automation setup (GitHub Actions)

| Workflow | Schedule (UTC) | Does |
|---|---|---|
| `.github/workflows/live-ingestion.yml` | every hour at minute 17 | stores current modelled weather and air quality |
| `.github/workflows/daily-history.yml` | 03:43 daily | appends new ERA5 and CAMS hours |
| `.github/workflows/daily-training.yml` | after the history refresh | trains and scores challengers (`TRAINING.md`) |
| `.github/workflows/forecast.yml` | after each good live ingestion, if switched on | runs the four agents (`AGENTS.md`) |

All can also be started by hand (**Run workflow**). They use a free
GitHub-hosted Ubuntu runner and Python 3.13, and need no local files.

## Steps

1. **Secrets** (before merging): GitHub repository > Settings > Secrets and
   variables > Actions > New repository secret. Add `OPENWEATHER_API_KEY`,
   `AQICN_TOKEN`, `HOPSWORKS_API_KEY`, `HOPSWORKS_PROJECT`. Type the values
   there; never put them in a file or chat.
2. Check that the Hopsworks key does not expire before the submission.
3. **Push the branch**, open a pull request into `main` and merge it.
   Schedules and the Run workflow button only work from the default branch.
4. Actions tab > **Live ingestion** > Run workflow. Then run **Daily history
   refresh** once. Read both logs.

## What to expect

- The repository is public, so runners are free and **logs are public**. Logs
  hold statuses, counts and the Hopsworks project URL, never keys or AQICN
  readings.
- GitHub may start scheduled runs late or skip them when busy. A missed hour
  of live data cannot be recovered.
- GitHub disables schedules in a public repository after 60 days without
  activity.
- Each insert starts a Hopsworks job (about 90 s): about 24 live jobs a day.

## Live data

Group `live_modelled_conditions`, key (city, provider, event_time):

| Provider | Holds |
|---|---|
| `openweather_current` | weather; rain empty when not reported |
| `openweather_air_pollution` | pollutants, AQI on OpenWeather's 1-5 scale |
| `openmeteo_best_match`, `_gfs_seamless`, `_ecmwf_ifs025` | weather, latest complete hour |
| `openmeteo_cams_global` | pollutants, US AQI, UV |

- All rows are **modelled**, not measured. `available_at` is when the pipeline
  first fetched them; a stored reading is never rewritten.
- Readings older than 3 hours or more than 50 km away are rejected.
- **AQICN:** only a status is logged. Its readings are not stored until the
  provider's permission is confirmed.

A run first checks which providers are already stored for the current UTC hour
and reads only the others; see `docs/CRON_JOB_SETUP.md`, which also covers the
optional external trigger.

## Daily history

Downloads from 7 days before the latest stored hour. New hours are appended.
Stored hours whose values changed are **reported** (log and run summary) and
not overwritten.

## When a run fails

| Exit | Meaning |
|---|---|
| 0 | stored; single-provider problems show as warnings |
| 1 | nothing usable, or Hopsworks failed |
| 2 | a secret is missing |

## Local run (PowerShell)

```powershell
python scripts/ingest_live.py --dry-run
```

```powershell
python scripts/refresh_history.py --dry-run
```

On Windows set `CA_BUNDLE_FILE` first if a valid certificate is rejected.
