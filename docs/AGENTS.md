# Agents

Built 27 December 2026. The hourly run is on since 27 December 15:21 UTC; no notification is ever
sent.
The `forecast_ledger` group was created that day with one manual upload.

    python scripts/run_agents.py --offline            # dry run
    python scripts/run_agents.py --offline --store    # keep local state
    python scripts/run_forecast.py --store            # Forecast Agent only
    python scripts/simulate_agents.py --start 2026-06-01 --days 7
    pip install -r requirements-agents.txt -c constraints.txt

## Graph

LangGraph, one typed `AgentState` (`src/agents/graph.py`):

    restore -> forecast -> ledger -> alerts -> report -> notify -> drift -> save

A failing node is recorded in `errors` and the event log; later nodes still
run. Local state is one SQLite file, `data/processed/agents/agent_state.db`
(ledger, scores, alerts, reports, events, drift history).

## State and logs in Hopsworks

Checked against the real project on 27 December 2026: the 02:53 UTC run created
`agent_state` (1 row) and `drift_log` (23 rows), read back equal to the local
rows, in 4 minutes (two upload jobs). A second run in the same hour, from an
empty local file, restored the active UV alert, repeated no alert or report and
stored nothing, in 36 seconds. Not yet seen for real: a new hour, a changed or
resolved alert, a failure. `agent_call_log` appears with the first LLM call.

| Group (offline, version 1) | One row per | Key |
|---|---|---|
| `agent_state` | snapshot: active alerts, last report, drift breaches, errors | `state_id` |
| `agent_call_log` | LLM call: prompt, response, latency, status | `call_id` |
| `drift_log` | drift check, day and status: score, threshold, action | `drift_id` |
| `forecast_scores` (not created yet) | scored forecast, with the baseline | `forecast_id` |

- A cloud machine starts empty. `restore` loads the newest snapshot (up to 7
  days old) and 22 days of ledger and scores.
- A snapshot is uploaded only when alerts, the report, drift or errors changed,
  before a stored alert would lapse, or after 24 h: each upload is a Spark job.
- The ledger is uploaded last. A full hour there (192 rows) with nothing unsent
  means the run finished, so a repeated trigger stops after reading.
- If the state cannot be read it is unknown, not empty: the run still forecasts
  but sends no alert or report and saves no state.
- LLM status is `ok`, `failed` or `rejected` (text not used). Text is cut at
  8,000 characters and known secrets are removed.
- `--remote` uses its own local file, `remote_state.db`.
- Per-node run events (latency, errors) stay local; a run's errors are in the
  snapshot.

## Hourly run

`.github/workflows/forecast.yml` ("Hourly agents") starts when **Live ingestion**
succeeds, whoever started that. It needs `SCHEDULED_FORECASTS`, set on 27
December. First real run: 15:21 UTC, 5 minutes, 192 forecasts, no errors.

A dependent workflow was chosen over a job inside Live ingestion: an agent
failure cannot turn a good ingestion red, it has its own lock, time limit and
retry, and ingestion keeps its small install. It needs no timer. The cost is a
second runner, which is free for a public repository.

| Situation | What happens |
|---|---|
| Ingestion late | the forecast is for the hour in which the agents run |
| Ingestion from a fork, another branch or a pull request | ignored |
| Run by hand from another branch | always a dry run |
| Ingestion failed | no agent run; the next good ingestion starts one |
| Ingestion triggered twice | the second run waits, finds the hour complete, stops |
| Agents failed | retried by the next trigger, **Re-run jobs**, or by hand |
| An upload failed | its rows go to the next run in a GitHub cache (`agent-outbox`) |
| That cache is lost too | an alert may repeat, with the same `delivery_id` |
| Registry unreachable | the cached champion, after a hash check; else no forecast |
| Inputs missing | affected values are `unavailable`, never guessed |

**Switch on** (after the branch is on `main`): GitHub > Settings > Secrets and
variables > Actions > Variables > New variable, `SCHEDULED_FORECASTS` =
`enabled`. First run Actions > Hourly agents > Run workflow with `dry_run` on.

**Switch off:** delete the variable. Runs then skip. Nothing else is affected.

**Repair:** open the failed run and read its warnings, which name the agent.
Then **Re-run jobs**. If a Hopsworks job keeps failing, read its log there; rows
wait in the outbox meanwhile (GitHub drops caches unused for 7 days). To force a
forecast by hand, run the workflow with `dry_run` off.

## Forecast Agent and ledger

- Champion from `champion.resolve` (registry, then verified cache, then pin);
  inputs from `live_inputs.load_live`; values and statuses from
  `Bundle.forecast`. Eight outputs, +1 to +24 h.
- Identity is (model, registry version, issue hour, target hour, output).
  A stored identity is never rewritten, so repeated runs add nothing.
- Unavailable values are not recorded; a later run in the hour can add them.
- Inputs are model output (GFS, CAMS). Nothing here is a station measurement.
- `--remote` copies pending rows to the `forecast_ledger` feature group and
  marks them only after reading them back. Checked against the real group on
  27 December 02:04 UTC: 192 rows for issue hour 02:00, values equal to the
  local ones, and a replayed upload added nothing.

Actual values are never written to the ledger: they go to `forecast_scores`.

## Alert Agent

Rules, sources and severities are in `config/alert_rules.json`.

| Hazard | Source of bands | Bands used |
|---|---|---|
| Air quality | US EPA AirNow | AQI 101, 151, 201, 301 |
| UV | WHO | 3, 8 |
| Heat (temperature and humidity) | US NWS heat index | 80, 90, 103, 125 F |
| Wind | Met Office Beaufort | 11, 17, 25 m/s |

- Audiences: general, sensitive, outdoor. Which severity each gets is a project
  choice, not part of the sources.
- Humidity has no separate threshold: it acts through the heat index. There is
  no cold rule. Rainfall can never be used by a rule (checked when loading).
- The NWS low and high humidity adjustments to the heat index are not applied
  (their source page could not be fetched).
- Wind forecasts are hourly values, not gusts.
- Notify on new or escalated; remind after 24 h; resolve only on complete,
  fresh data; expire silently. Missing or stale data is never "all clear".

## Weather Report Agent

One report per Karachi date, plus on a new or escalated alert, a change in
availability, a 3 C change in the maximum, or an AQI band change. Text is built
from the forecast only, with times in PKT.

The fixed text is always kept as `plain_text`.

## LLM wording (Groq)

First real call 27 December, 19:21 UTC; its report was rejected for not using
the word "alert". A dry run on 28 December was rejected for the same reason after
the instructions asked for it, so the check no longer needs that word; severity,
hazard and audience are still required. That run's alert wording passed.
Code in `src/agents/llm.py`, settings in `config/llm_config.json`. It words alerts (for each audience) and
the report. It never decides whether there is an alert or how severe it is.

- **Fallback:** `openai/gpt-oss-120b`, then `openai/gpt-oss-20b`, then the fixed
  text. If both fail, no more calls are made in that run.
- **Free limits** (Groq docs, 27 December): 10 requests a minute and 100 a day
  per model. A run makes one call for all alerts and one for a report, only when
  there is something to write. Going over the limit gives an error, not a charge.
- **Checks:** the text is dropped if it adds a number, claims safety or
  certainty, or loses the severity, hazard or peak value (alerts), the alerts,
  their audience, missing data or "experimental" for rain (report), or if the
  report mentions missing data that the forecast does not. Each alert is checked on its
  own. A right number given to the wrong thing would **not** be noticed.
- **Log:** every call goes to `agent_call_log`: `ok`, `failed` or `rejected`.
- **Data sent:** forecast values, alert rules and wording. Nothing personal.

**Switch on:** create a free key at <https://console.groq.com/keys> without
adding a payment method. GitHub > Settings > Secrets and variables > Actions:
secret `GROQ_API_KEY`, then variable `AGENT_LLM` = `enabled`. Locally: put the
key in `.env` and run `python scripts/run_agents.py --llm` (a dry run).
**Switch off:** delete the variable.

## Drift Monitoring Agent

`config/drift_config.json`; reference built by
`scripts/build_drift_reference.py` from 2024-2025 only.

| Check | Window | Breach | Evidence needed |
|---|---|---|---|
| Missing inputs | 14 days | over 10% | inputs loaded |
| Input PSI | 14 days | above the calibrated threshold | 288 hours |
| Prediction PSI | 14 days | above the calibrated threshold | 288 forecast hours |
| Error | newest 14 scored days | 1.5 x the 2025 error | 144 scored hours |

- Calibrated PSI thresholds are high (0.25 to 3.2) because a fortnight differs
  a lot from a season anyway, so **input and prediction drift checks are weak**.
- Error is scored only after ERA5 (6 days) or CAMS (24 h) publication. The checks
  use only the model version now in use.
- Retraining is recommended for an error breach, or input drift in two
  monitored days running. The team is told once per day and reason: a warning on
  the run page and a `team` message, which like all others is not sent anywhere.
- With `DRIFT_TRAINING` = `enabled` (a repository variable) it then starts Daily
  model training, at most every 72 hours; a failed start is tried again the next
  hour. The new model still replaces the champion only through the promotion
  rule and `MODEL_PROMOTION`. `drift_log.action` says what was done. To switch it
  off, delete the variable.
- With the ledger starting empty, performance checks cannot report before the
  submission deadline for weather outputs (ERA5 delay plus 144 hours).

## Live scores

`drift.score` matches each stored forecast to the reference value of its target
hour and metric, once, for every model version. `scoring.py` summarises by
version, metric and hours ahead (1-6, 7-12, 13-18, 19-24, all) on the run page.

- MAE, RMSE and R2; no R2 for direction; Brier for rain probability. The
  baseline (value 24 h earlier) is scored on the same rows. It was not published
  at issue time, so it is a yardstick.
- References are ERA5 and CAMS: **modelled**, not station measurements. Rainfall
  stays marked experimental.
- Forecasts without a published value are counted as pending, never estimated.
- Checked read only on 27 December: 192 stored forecasts, 0 scored, 88 pending,
  104 future. From the present label delay, those of 27 December become scorable
  about 29 December (AQI, UV) and 3 January (weather).

## Checks

340 offline tests (335 passed, 5 skipped on Windows). A 7-day hourly simulation on June
2026 history: 169 runs, 32,256 ledger rows, no duplicates, 6 new alerts, 36
reminders, 8 reports, about 1.8 s a run. It tests behaviour, not accuracy: the
served bundle was trained on those rows. One live run: about 11 s, 414 MB peak.
