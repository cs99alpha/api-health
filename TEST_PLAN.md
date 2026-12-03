# Test plan: API health-check job

## Scope
**In scope (automated, no network, no real SMTP):** the per-endpoint check logic (status and JSON checks, retry, truncation, redirects), the run-level behaviour (disabled endpoints, isolation of failures), report building ([OK]/[ALERT] subject, IST timestamps, HTML escaping), the email path with a fake SMTP class, the no-recipients path, exit codes, and the shipped `endpoints.json`.

**Out of scope for automation (manual):** real SMTP delivery and how the email renders in a mail client, GitHub's scheduler (cron timing, delays, skipped runs), the live API's behaviour, and what `/validator/submit` does behind the scenes (see Risks).

## Scenarios
The table below is generated from the scenario lists in `tests/test_health_report.py` (`python tests/test_health_report.py --print-table`). A test fails if it goes stale.

<!-- scenarios:start -->
| # | Case | Condition | Expected result | Type |
|---|---|---|---|---|
| 1 | Pincode-shaped 200 | Array, Status Success, PostOffice non-empty | Healthy | Automated |
| 2 | 200, Status is Error | [0].Status = Error | Unhealthy | Automated |
| 3 | 200, PostOffice null | Status Success but PostOffice = null | Unhealthy | Automated |
| 4 | 200, PostOffice empty | Status Success but PostOffice = [] | Unhealthy | Automated |
| 5 | 200, body is an object | JSON object instead of an array | Unhealthy (no crash) | Automated |
| 6 | 200, empty array | Body is [] | Unhealthy (no crash) | Automated |
| 7 | 200, JSON field missing | Configured path data.status absent | Unhealthy | Automated |
| 8 | 200, JSON field wrong value | data.status = fail, expected ok | Unhealthy | Automated |
| 9 | 200, non-JSON body | HTML body while a JSON check is configured | Unhealthy (no crash) | Automated |
| 10 | 200, malformed JSON | Truncated JSON with a JSON content-type | Unhealthy (no crash) | Automated |
| 11 | 201 listed as expected | expected_status [200, 201], server returns 201 | Healthy | Automated |
| 12 | 204 listed as expected | expected_status [204], server returns 204 | Healthy | Automated |
| 13 | 301 redirect to 200 | 301 with Location, then 200 at the target | Healthy (redirect followed) | Automated |
| 14 | 302 redirect to 200 | 302 with Location, then 200 at the target | Healthy (redirect followed) | Automated |
| 15 | 400 response | Server returns 400 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 16 | 401 response | Server returns 401 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 17 | 403 response | Server returns 403 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 18 | 404 response | Server returns 404 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 19 | 405 response | Server returns 405 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 20 | 422 response | Server returns 422 (not in expected list) | Unhealthy (detail includes body) | Automated |
| 21 | 422 expected | expected_status [422] (intentionally invalid body check) | Healthy | Automated |
| 22 | 500 response | Server returns 500 | Unhealthy (not retried) | Automated |
| 23 | 502 response | Server returns 502 | Unhealthy (not retried) | Automated |
| 24 | 503 response | Server returns 503 | Unhealthy (not retried) | Automated |
| 25 | Timeout | httpx.TimeoutException on both attempts | Unhealthy (retried once) | Automated |
| 26 | Connection error | httpx.ConnectError on both attempts | Unhealthy (retried once) | Automated |
| 27 | Transient failure then success | ConnectError, then 200 on the retry | Healthy | Automated |
| 28 | Huge error body | 500 with a 10 KB HTML body | Unhealthy (detail truncated to 160 chars) | Automated |
| 29 | Disabled endpoint | enabled: false next to a healthy endpoint | Skipped, never requested, not counted as a failure | Automated |
| 30 | One failure among several | A healthy, B returns 500, C healthy | Only B is DOWN; A and C report correctly | Automated |
| 31 | JSON path syntax | Dotted and indexed paths such as a.b[1].c | Resolves values; missing steps are reported as missing | Automated |
| 32 | Shipped endpoints.json | Load the real config file | Pincode and /validator/submit both enabled, each with its expected-status and JSON checks | Automated |
| 33 | Subject prefix OK | All enabled endpoints healthy | Subject starts with [OK] | Automated |
| 34 | Subject prefix ALERT | At least one endpoint DOWN | Subject starts with [ALERT] | Automated |
| 35 | IST timestamp | 09:00 UTC | Subject and text show 2026-12-02 14:30 IST | Automated |
| 36 | HTML escaping | Error body contains a script tag | HTML report has no raw script tag | Automated |
| 37 | Email path | REPORT_TO has two recipients; fake SMTP | Both recipients addressed, multipart/alternative, STARTTLS then login then send | Automated |
| 38 | No recipients | REPORT_TO unset | Report printed, SMTP never used | Automated |
| 39 | Exit code, endpoint DOWN | One endpoint returns 500 | Exit code 1, email still sent first | Automated |
| 40 | Exit code, all healthy | All endpoints healthy | Exit code 0 | Automated |
| 41 | Exit code, email failure | Endpoints healthy but SMTP raises | Exit code 2 | Automated |
| 42 | Manual workflow run | Actions tab, API health check, Run workflow | Run finishes; green if all healthy, red if any DOWN; email arrives either way | Manual |
| 43 | Email formatting | Open the received email in the real mail client (web and phone) | [OK]/[ALERT] subject, IST time, HTML table renders, plain-text part readable | Manual |
| 44 | Live pincode probe | python health_report.py locally with no REPORT_TO | Pincode shows UP with latency; submit shows SKIP | Manual |
| 45 | Scheduled run | Wait past the next :00 or :30 mark | A run with event schedule appears (delays of several minutes are normal) | Manual |
| 46 | Forced failure | On a branch, break the pincode URL and run the workflow | Run is red and an [ALERT] email arrives | Manual |
| 47 | Submit check in first email | Read the first real report | Validator submit shows UP; if DOWN, the detail line says why and the config is tuned | Manual |
<!-- scenarios:end -->

## Manual checks
1. **Workflow run:** Actions tab, "API health check", Run workflow. Confirm the run is green when all enabled endpoints are healthy.
2. **Email arrives:** with `REPORT_TO` set to your own address only, confirm one email arrives with an [OK] or [ALERT] prefix and an IST timestamp.
3. **Formatting:** open it in Gmail (web and phone). The table should render, and the plain-text version should be readable.
4. **Forced failure:** on a branch, change the pincode URL to something invalid, run the workflow, and confirm a red run plus an [ALERT] email.
5. **Schedule:** after merging, confirm a run with event `schedule` appears around :00/:30 (it may be late).

## Environment and data needed
- Python 3.12+ and `httpx` (automated tests need nothing else, and run without network access).
- For manual checks: a GitHub repo with the secrets/variables listed in the README, an SMTP account (a dedicated mailbox), and your own address as the only recipient.
- Test data is built into the tests (pincode-shaped JSON for 110023); no live data is required.

## Pass / fail criteria
- **Pass:** `python -m unittest discover -s tests -v` reports 0 failures and 0 errors, and manual checks 1 to 3 succeed.
- **Fail:** any failing automated test, a crash instead of an UNHEALTHY result for any scenario above, or an email with a missing or wrong [OK]/[ALERT] prefix.

## Risks
- **`/validator/submit` side effects are unknown.** It is enabled with dummy values and, in the browser, answers 200 `success: true` "No validation error! Go ahead." (even for a wrong date), so it looks like a form pre-check. Whether the backend logs, rate-limits or calls a paid service per request is not known: watch the backend after the first runs, and set `"enabled": false` if anything looks off.
- It cannot detect bad PAN/company/date data: those errors come from a different call (not yet identified).
- Tests use mocked responses, so they do not prove the live API still matches the assumed pincode shape. Manual check "Live pincode probe" covers that.
- Scheduled runs are approximate (delays, skips) and are auto-disabled after 60 days without repo activity in public repos.
- 48 emails per recipient per day may hit SMTP provider limits or become noise as the list grows.
- A failed email send exits with code 2, so the run shows red even when the APIs are fine.
