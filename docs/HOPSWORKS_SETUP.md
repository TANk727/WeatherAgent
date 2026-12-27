# Hopsworks setup

Checked against official sources on 25 December 2026. `hopsworks` 5.2.5,
matching the server, is installed in `.venv` (`pip check` clean). The read-only
check passed: authentication, project access, Feature Store and Model Registry
handles. A 24-row write test passed, then the full history was uploaded (see
"Full history").

## 1. Account and key

1. Register at <https://run.hopsworks.ai?tier=free> (no card needed).
2. Create one project in the web UI.
3. Account Settings > API > New API key. Set an expiry date after the
   submission (5 January 2027). Grant only what is needed: `PROJECT`,
   `FEATURESTORE`, `MODELREGISTRY`, `JOB`, `KAFKA`, `DATASET_VIEW`,
   `DATASET_CREATE`. A 403 (error 320004) means a scope is missing.
4. Put the values in `.env` with a text editor, never in chat:

       HOPSWORKS_API_KEY=
       HOPSWORKS_PROJECT=

## 2. Install

    .\.venv\Scripts\python.exe -m pip install "hopsworks[python]==5.2.5"

A dry run of 5.3.1 (same dependency versions when switching to 5.2.5) resolved together with pandas, NumPy, scikit-learn, PyTorch,
Statsmodels, LangGraph, SHAP and Streamlit on Python 3.13.7 for Windows,
without conflicts:

| Package | Resolved | Constraint from hopsworks |
|---|---|---|
| hopsworks | 5.2.5 | Python 3.10-3.14 |
| pandas | 2.3.3 | below 2.4 (no pandas 3) |
| numpy | 2.4.6 | below 2.5 |
| pyarrow | 26.0.1 | 17 to below 27 |
| protobuf | 6.33.6 | below 7 |
| scikit-learn, torch, statsmodels | 1.10.0, 2.16.0, 0.15.0 | none |
| langgraph, shap, streamlit | 1.3.6, 0.54.1, 1.69.0 | none |

A dry run does not prove the packages import or work together at run time.
To undo, delete `.venv` and recreate it.

On Windows the `python` extra skips `hops-deltalake`, so Delta (the SDK
default) cannot be written. Use `time_travel_format="HUDI"`.

## 3. Check

    python scripts/check_hopsworks.py

Read-only. Exit 0 passed, 1 failed, 2 not configured.

## TLS

The SDK's `login()` defaults to **not verifying** certificates, and the
`HOPSWORKS_HOSTNAME_VERIFICATION` variable overrides the argument. Always
connect through `src/feature_store/connection.py`, which forces verification.
Set `CA_BUNDLE_FILE` if a valid certificate is rejected.

## Write verification (25 December 2026)

    python scripts/verify_hopsworks_write.py            # local checks only
    python scripts/verify_hopsworks_write.py --write    # insert, read, reinsert

**How a Windows write works:** a Hudi group is a stream group. The SDK sends
rows to Hopsworks Kafka, and a Spark job on Hopsworks writes the offline table.
Reads go through the Hopsworks query service. Linux or GitHub Actions is not
needed.

**Kafka TLS:** the server leaves hostname checking unset, so the SDK turns it
**off** for Kafka. Every insert must pass `WRITE_OPTIONS` from
`src/feature_store/weather_reference.py`, which turns it on. All three brokers
accepted it. Never call `insert()` without it.

| Result | Value |
|---|---|
| First insert | 24 inserted, 0 updated; 24 rows read, no differences |
| Same rows again | 0 inserted, 24 updated; still 24 rows |
| Jobs | two, both succeeded, roughly 1.5 minutes each |
| Stored types | double, string, boolean, timestamp (UTC) |

- Groups returned by `get_feature_groups()` have no columns or keys; fetch with
  `get_feature_group(name, version=1)` before comparing schemas.
- Statistics are disabled on this group to save compute.
- Insert in large batches: each insert starts a job.

## Full history (25 December 2026)

    python scripts/ingest_history.py            # local validation only
    python scripts/ingest_history.py --write    # upload what is missing, verify

| Dataset | Rows uploaded | Time incl. verification | New jobs |
|---|---|---|---|
| ERA5 | 25,968 (24 already stored, untouched) | 117 s | 1 |
| CAMS | 26,112 | 127 s | 1 |

A second run uploaded nothing and started no job. See
`HISTORICAL_DATA.md` for how resuming works.

## Quotas read from the project

Storage and feature store quotas are unset (-1). Compute quota is 60,000,000
seconds; the used counter still read 0 after 80 jobs (27 December), so it does
not count them (they run on Kubernetes) and gives no protection. 1 of 100 Kafka
topics is in use. Dollar cost and inactivity rules are not exposed.

### Use (27 December 2026)

Measured: 80 jobs since 24 December, mean about 95 s of run time each. A job asks
for a 1-core 2 GB driver and one 1-core 4 GB executor (at most two). 9 of 57
live-ingestion jobs failed and were rerun. All tables hold about 160 MB; old file
versions are being cleaned (`live_modelled_conditions`: 32 cleanups, 5 MB).

| Jobs per day | Now | With hourly agents (estimate) |
|---|---|---|
| Live ingestion, with reruns | about 29 | 29 |
| Features and history | 3-4 | 3-4 |
| Forecast ledger | 0 | 24, plus reruns |
| Agent state | 0 | 4-8 |
| Drift log, scores | 0 | 2-4 |
| LLM call log | 0 | 0 (LLM off) |
| **Total** | **about 33** | **about 65-75** |

That is about 2 hours of job time a day, 60 a month; at 2-3 cores, 0.4-0.7
million core-seconds a month, about 1% of the stated quota if it applied. Job
time is not known to be what Hopsworks bills. Training runs on GitHub and uses
Hopsworks only for reads; the registry is written only on promotion (off).

## Free tier

The [pricing page](https://www.hopsworks.ai/pricing) lists: $0, one project,
Feature Store and Model Registry, community support. Model serving is listed
only under pay-as-you-go. It does **not** state storage, feature group, compute
or inactivity limits; third-party figures conflict. Check the web UI.

## Feature groups

Defined in `src/feature_store/schemas.py`. The two reference groups,
`live_modelled_conditions` and the two engineered groups have been created (see `AUTOMATION_SETUP.md`). All are offline only at first.
Every group has `event_time`, `available_at`, `available_at_estimated`,
`source`, `data_type` and `ingested_at`; units are in the column names.

| Group (version 1) | Primary key (plus `event_time`) | `event_time` |
|---|---|---|
| `weather_reference_hourly` | city | observation hour |
| `air_quality_reference_hourly` | city | model hour |
| `live_modelled_conditions` | city, provider | provider timestamp |
| `station_measurements` | station_id | reading time |
| `forecast_inputs_hourly` | city, model, lead_day | valid time |
| `engineered_issue_features` | city, feature_set | issue time |
| `engineered_horizon_features` | city, feature_set, horizon_h | issue time |
| `forecast_ledger` | forecast_id | issue time |
| `agent_state` | state_id | run time |
| `agent_call_log` | call_id | call time |
| `drift_log` | drift_id | check time |
| `forecast_scores` | forecast_id | target hour |

- **Versioning:** state the version explicitly (leaving it out creates a new
  one). Bump it for any change of meaning, unit or key.
- **Duplicates:** run `deduplicate()` before insert; rows with the same key are
  updated, not appended. Forecast IDs are deterministic.
- **Point in time:** select inputs with `available_at <= issue time`. For
  historical rows it is estimated and flagged.
- **Free tier:** batch log inserts (for example daily), since each insert can
  start a job.
- **Licensing:** AQICN forbids redistributing cached or archived data. Do not
  upload AQICN readings without permission.
