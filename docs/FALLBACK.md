# Running without Hopsworks

## The outage

On 29 December 2026 the Hopsworks Free plan's monthly budget was reached and
compute was frozen. Live ingestion failed from 04:17 UTC, the agents were
skipped, and the workflows were disabled at 16:36 UTC the same day. Stored data
was not deleted. Test results from before the outage are not affected.

## How it works

`.github/workflows/fallback.yml` follows every Live ingestion run.

- **Ingestion failed:** read the providers, forecast, run the agents, save to the
  private backup repository and publish the dashboard snapshot.
- **Ingestion succeeded:** upload what is waiting in the backup to Hopsworks.

The dashboard shows the last update time and the data source. The fallback stays
in place after Hopsworks returns.

## Decisions

| Decision | Reason |
|---|---|
| Storage is a private GitHub repository | Free, survives between runs and keeps a history. Private, so collected readings and models are not published. An Actions cache can be evicted. |
| Triggered by a failed ingestion | The normal pipeline is unchanged, and no switch has to be flipped by hand. |
| The agents' own SQLite store holds the state | It already marks rows not yet uploaded, so the existing upload functions send them later. |
| Model bundle comes from the backup | The model registry is in Hopsworks. The bundle is still checked against `model_registry.json`. |
| Daily training and history refresh stay off | Both need the Feature Store. |

## Gaps in the data

- Open-Meteo past hours can be read with `--missed-since`. They keep their real
  fetch time in `available_at`, so they are never mistaken for values known then.
- OpenWeather current readings for missed hours are not available. The gap stays.
- AQICN readings are never stored.
- No forecasts were made afterwards for missed hours. Any made later must be
  labelled backtests and kept out of the forecast ledger and live scores.

## Limits

- Scores and performance drift need ERA5 and CAMS reference values, which the
  fallback does not fetch. Forecasts are scored after they reach Hopsworks.
- Engineered features are not built during an outage.
- The upload back to Hopsworks has been tested with stand-ins only.

## Setup

1. Create a private repository with a README, for example `WeatherAgent-backup`.
2. Put `models/production` and `models/champion_cache` in it under `models/`.
3. Create a fine-grained token limited to that repository, with
   **Contents: read and write**, expiring after the submission.
4. In this repository add the secret `BACKUP_TOKEN` and the variable
   `BACKUP_REPOSITORY` (`owner/name`).
5. Merge the workflow to `main`, then enable **Live ingestion** and
   **Hourly agents**.
6. Once, run **Fallback without Hopsworks** by hand with `missed_since`.

To switch it off, delete `BACKUP_REPOSITORY`.
