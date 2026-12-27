# Agents

Built and pushed 27 December 2026. Not scheduled; no notification is ever sent.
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
| `agent_state` | agent run: active alerts, last report, drift breaches, errors | `state_id` |
| `agent_call_log` | LLM call: prompt, response, latency, status | `call_id` |
| `drift_log` | drift check, day and status: score, threshold, action | `drift_id` |

- A cloud machine starts empty. `restore` loads the newest snapshot (up to 7
  days old) and 22 days of ledger; `save` uploads new rows and reads them back.
- If the state cannot be read it is unknown, not empty: the run still forecasts
  but sends no alert or report and saves no state.
- If a save fails on a cloud machine, that run's new state is lost and the next
  run continues from the previous snapshot, so an alert may repeat.
- LLM status is `ok`, `failed` or `rejected` (text not used). Text is cut at
  8,000 characters and known secrets are removed.
- `--remote` uses its own local file, `remote_state.db`.
- Per-node run events (latency, errors) stay local; a run's errors are in the
  snapshot. Actual values and scores are recomputed, not stored.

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
- `.github/workflows/forecast.yml` has no schedule and writes only if the
  variable `SCHEDULED_FORECASTS` is `enabled` and `dry_run` is false.

The declared `forecast_ledger` schema changed: it gained city, bundle version,
family, unit and status, and lost the columns for actual values. Actuals are
kept in a separate local `scores` table so forecasts are never rewritten.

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

`--llm` (with `GROQ_API_KEY` and `GROQ_MODEL`) rewords it; the result is
dropped if it adds a number, claims safety or certainty, or loses the alerts.
It has not been run against the real service, and sends the report text to
Groq when used.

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
- Error is scored only after ERA5 (6 days) or CAMS (24 h) publication.
- Retraining is recommended for an error breach, or input drift in two
  monitored days running. Nothing is dispatched, trained or promoted.
- With the ledger starting empty, performance checks cannot report before the
  submission deadline for weather outputs (ERA5 delay plus 144 hours).

## Checks

290 offline tests (286 passed, 4 skipped). A 7-day hourly simulation on June
2026 history: 169 runs, 32,256 ledger rows, no duplicates, 6 new alerts, 36
reminders, 8 reports, about 1.8 s a run. It tests behaviour, not accuracy: the
served bundle was trained on those rows. One live run: about 11 s, 414 MB peak.
