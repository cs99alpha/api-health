# API health check

A scheduled GitHub Actions job that calls the endpoints in `endpoints.json` concurrently, builds a plain-text + HTML report (IST timestamps), and emails it on every run. The subject starts with `[OK]` or `[ALERT]`. If any enabled endpoint is DOWN the run exits non-zero (red in Actions), after the email is sent.

Requires Python 3.12+ and `httpx` (`pip install httpx`). Everything else is stdlib.

## Files
`health_report.py` (the job) · `endpoints.json` (what to check) · `tests/test_health_report.py` · `TEST_PLAN.md` · `.github/workflows/api-health.yml` (every 30 min + manual) · `.github/workflows/tests.yml` (push and pull request only)

## Repo secrets and variables
Settings > Secrets and variables > Actions.

| Name | Type | Notes |
|---|---|---|
| `REPORT_TO` | secret | Comma-separated recipients. Empty = print instead of sending. |
| `SMTP_USER` | secret | Login of the dedicated mailbox |
| `SMTP_PASS` | secret | Password or app password |
| `SMTP_HOST` | variable | e.g. `smtp.gmail.com` |
| `SMTP_PORT` | variable | Optional, default `587` (STARTTLS) |
| `SMTP_FROM` | variable | Optional, defaults to `SMTP_USER` |

## Run locally
```
pip install httpx
python health_report.py            # no REPORT_TO: prints the report, sends nothing
echo $?                            # 0 healthy, 1 an endpoint is DOWN, 2 email failed
```

## Run the tests
```
python -m unittest discover -s tests -v
```
No network and no SMTP are used. If you change scenarios, refresh the table in `TEST_PLAN.md` with `python tests/test_health_report.py --print-table` (a test fails when it is out of date).

## Trigger manually
Actions tab > "API health check" > Run workflow.

## Test the email path with only yourself
Locally, with your own address:
```
REPORT_TO=you@example.com SMTP_HOST=smtp.gmail.com SMTP_USER=bot@example.com \
SMTP_PASS=app-password python health_report.py
```
Or set the `REPORT_TO` secret to just your address, run the workflow manually, then restore the full list.

## Add an endpoint
Append an object to `endpoints.json`:
```json
{
  "name": "My API",
  "url": "https://example.com/health",
  "method": "GET",
  "headers": {"Authorization": "Bearer ..."},
  "body": {"any": "json"},
  "expected_status": [200],
  "timeout": 10,
  "enabled": true,
  "json_check": [
    {"path": "[0].Status", "equals": "Success"},
    {"path": "[0].PostOffice", "non_empty_list": true}
  ]
}
```
Only `name` and `url` are required. Defaults: GET, any 2xx, 10 s timeout, enabled. `json_check` is one check or a list; `path` is dotted/indexed (`data.items[2].id`, `[0].Status`). Redirects are followed, so `expected_status` applies to the final response. Transport errors and timeouts are retried once; HTTP error statuses are not. Do not put secrets in `endpoints.json` (it is committed).

**Write endpoints:** be careful with anything that saves data. Use dummy values, never real people's details (the repo should stay private), and ask the API owner what a safe check looks like.

## GitHub Actions caveats
- The cron is in **UTC** (`*/30 * * * *` is the same in every timezone, but be careful if you change it). Reports show IST.
- Scheduled runs can be delayed by several minutes, and GitHub may skip some at busy times. "Every 30 minutes" is approximate, not guaranteed.
- The minimum schedule interval is 5 minutes.
- In a public repo, scheduled workflows are automatically disabled after 60 days without repo activity. Re-enable them from the Actions tab.
- Email volume: every 30 minutes is 48 emails per recipient per day. Gmail SMTP is fine for a short list; reconsider (provider limits, inbox noise) if the list grows.

## Open questions and assumptions
- `/validator/submit` is enabled with dummy values and checks for `success: true`. It only validates the "Required" rules (a wrong date still returns 200 success). The actual PAN/company/date verification is a different API call that still needs to be identified. Backend side effects of the submit call are unknown.
- Failures are retried only for transport errors/timeouts; 5xx responses are not retried.
- A failed email send makes the run exit 2 (red) even if all APIs are healthy. Say if you would rather it stay green.
- Every run emails everyone, as requested, including when healthy.
- `httpx` is installed unpinned in the workflows; pin it if you want reproducible runs.
