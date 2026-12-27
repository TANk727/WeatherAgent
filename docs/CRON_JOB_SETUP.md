# cron-job.org: supplementary scheduler

cron-job.org only **asks** GitHub to start `live-ingestion.yml`. GitHub Actions
still runs it, secrets stay in GitHub, and the workflow's own `17 * * * *`
schedule stays as a backup. The hourly agents follow Live ingestion by
themselves: do not add a cron job for them.

## 1. Create the GitHub token

1. Sign in to GitHub. Profile picture > **Settings** > **Developer settings**.
2. **Personal access tokens** > **Fine-grained tokens** > **Generate new token**.
3. Fill in:

   | Field | Value |
   |---|---|
   | Token name | `agentweather-cron` |
   | Expiration | Custom: **10 January 2027** |
   | Resource owner | `TANk727` |
   | Repository access | **Only select repositories** > `WeatherAgent` only |
   | Repository permissions | **Actions: Read and write** |

4. **Metadata: Read-only** is added automatically. Add nothing else, and no
   account permissions.
5. **Generate token**. It is shown once. Paste it straight into cron-job.org
   (step 2). Do not put it in chat, a file, a screenshot or `.env`.

## 2. Create the cron job

Create a free account at <https://cron-job.org>, turn on two-factor
authentication if offered, and create a cronjob. Screen labels may differ a
little from these.

| Setting | Value |
|---|---|
| Title | `AgentWeather live ingestion` |
| URL | `https://api.github.com/repos/TANk727/WeatherAgent/actions/workflows/live-ingestion.yml/dispatches` |
| Time zone | `Asia/Karachi` |
| Schedule | every hour at minute 17 (`17 * * * *`) |
| Request method | `POST` |
| Request body | `{"ref":"main"}` |
| Save responses | on |
| Notifications | on failure, on recovery, and when the job is disabled |

Headers (replace `<YOUR_TOKEN>` only inside cron-job.org):

| Name | Value |
|---|---|
| `Authorization` | `Bearer <YOUR_TOKEN>` |
| `Accept` | `application/vnd.github+json` |
| `X-GitHub-Api-Version` | `2026-03-10` |
| `Content-Type` | `application/json` |

Do a **test run** before enabling the job.

**One point to confirm in that test:** GitHub rejects requests with no
`User-Agent` (403), and cron-job.org does not let you set that header. Its
documentation does not say what it sends. If the test returns 403 mentioning
User-Agent, stop: this service will not work.

## 3. Verify

**Dispatch accepted** (cron-job.org > job history): status `200`, with
`workflow_run_id` and `html_url` in the response. This only means GitHub
accepted the request.

| Status | Likely cause |
|---|---|
| 401 | token wrong, expired or revoked, or `Bearer ` missing |
| 403 | permission or `User-Agent` problem; read the response body |
| 404 | wrong URL, or the token cannot access this repository |
| 422 | wrong body or branch name |

**Workflow completed**: open the `html_url`, or GitHub > **Actions** >
**Live ingestion**.

- The run's event is `workflow_dispatch` (same label as a manual run).
- It has a green tick, and the **Run** step log ends with
  `inserted=... already_stored=... differences=0`.

cron-job.org alerts cover the request only. For failed runs, check your GitHub
notification settings and look at the Actions tab daily.

Check after the first trigger, then after 24 hours: there should be one
dispatched run for each hour.

## 4. Repeat runs and the hourly guard

`scripts/ingest_live.py` asks Hopsworks, before calling any provider, which
providers already have a row first stored (`available_at`) in the current UTC
clock hour. It reads only the others.

| Situation | What happens |
|---|---|
| All six stored providers done | exit 0; no provider calls, no insert job |
| Some done | only the missing ones are read; a failed retry is a warning |
| None done | everything is read, including the AQICN status check |
| The check itself fails | warning, then everything is read |
| Two live runs at once | prevented by concurrency group `hopsworks-live` |
| Same `(city, provider, event_time)` | never written twice |

`--force` skips the check. A skipped run still uses a runner: it installs
packages and reads Hopsworks.

Limits:

- A provider that returns an observation already stored in an earlier hour
  stores nothing, so later runs in that hour ask it again (no insert).
- AQICN is checked only when nothing is stored yet for the hour.
- A local run at the same moment as a workflow run is not guarded.

The guard takes effect once this change is merged into `main`.

## 5. Staggered backup

After the guard is on `main`, clone the cron job with title
`AgentWeather backup` and schedule `47 * * * *`. It does real work only if the
hour is still incomplete.

It protects against a missed or failed `:17` run, not against cron-job.org or
GitHub being down.

## 6. Security and revocation

| Risk | Limit it |
|---|---|
| cron-job.org stores your token | one repository, one permission, short expiry |
| A leaked token can start, cancel and re-run workflows, disable them, and delete runs, logs and caches | revoke at once if in doubt |
| Someone gets into your cron-job.org account | unique password and two-factor authentication |
| Token visible in screenshots or exports | never share the headers screen |

The token cannot change code or read the values of repository secrets.

**To revoke** (after submission, or at once if exposed):

1. GitHub > **Settings** > **Developer settings** > **Personal access tokens**
   > **Fine-grained tokens** > **Delete** beside `agentweather-cron`.
2. Disable or delete both cron jobs.
3. If exposed: check the Actions tab for runs or deletions you did not make,
   and check that both workflows are still enabled.

A new token is needed if collection must continue after 10 January 2027.
