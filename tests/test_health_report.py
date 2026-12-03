"""Tests for health_report.py: stdlib unittest + httpx.MockTransport. No network, no real SMTP.

Run:            python -m unittest discover -s tests -v
Print the table for TEST_PLAN.md:   python tests/test_health_report.py --print-table
"""
import sys
import unittest
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import health_report as hr  # noqa: E402

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)  # == 2026-12-02 14:30 IST

PINCODE_OK = [{
    "Message": "Number of pincode(s) found:5", "Status": "Success",
    "PostOffice": [{"Name": "Sarojini Nagar", "District": "South West Delhi",
                    "State": "Delhi", "Pincode": "110023"}],
}]
PLAIN = {"name": "plain", "url": "https://example.test/x", "method": "GET"}
FIELD = dict(PLAIN, name="field", json_check={"path": "data.status", "equals": "ok"})
PINCODE_EP = next(e for e in hr.load_endpoints(ROOT / "endpoints.json") if "/pincode/" in e["url"])


def resp(status, **kw):
    """Outcome factory: a fresh httpx.Response per call."""
    return lambda: httpx.Response(status, **kw)


class Sequence:
    """MockTransport handler: returns/raises outcomes in order; the last one repeats."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def __call__(self, request):
        item = self.outcomes[min(self.calls, len(self.outcomes) - 1)]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return item()


@dataclass
class Scenario:
    case: str
    condition: str
    endpoint: dict
    outcomes: list
    healthy: bool
    calls: int = 1               # expected number of HTTP attempts
    detail_has: str = ""         # substring expected in the error detail
    max_detail: int = 0          # if set, detail must be <= this many chars
    note: str = ""               # extra text for the expected-result column


def _scenarios():
    s = []
    add = s.append
    add(Scenario("Pincode-shaped 200", "Array, Status Success, PostOffice non-empty",
                 PINCODE_EP, [resp(200, json=PINCODE_OK)], True))
    add(Scenario("200, Status is Error", "[0].Status = Error",
                 PINCODE_EP, [resp(200, json=[{"Status": "Error", "PostOffice": None}])], False,
                 detail_has="[0].Status"))
    add(Scenario("200, PostOffice null", "Status Success but PostOffice = null",
                 PINCODE_EP, [resp(200, json=[{"Status": "Success", "PostOffice": None}])], False,
                 detail_has="non-empty list"))
    add(Scenario("200, PostOffice empty", "Status Success but PostOffice = []",
                 PINCODE_EP, [resp(200, json=[{"Status": "Success", "PostOffice": []}])], False,
                 detail_has="non-empty list"))
    add(Scenario("200, body is an object", "JSON object instead of an array",
                 PINCODE_EP, [resp(200, json={"Status": "Success", "PostOffice": [1]})], False,
                 note="no crash"))
    add(Scenario("200, empty array", "Body is []",
                 PINCODE_EP, [resp(200, json=[])], False, note="no crash"))
    add(Scenario("200, JSON field missing", "Configured path data.status absent",
                 FIELD, [resp(200, json={"data": {}})], False, detail_has="not found"))
    add(Scenario("200, JSON field wrong value", "data.status = fail, expected ok",
                 FIELD, [resp(200, json={"data": {"status": "fail"}})], False, detail_has="expected"))
    add(Scenario("200, non-JSON body", "HTML body while a JSON check is configured",
                 FIELD, [resp(200, text="<html>maintenance</html>")], False,
                 detail_has="not valid JSON", note="no crash"))
    add(Scenario("200, malformed JSON", "Truncated JSON with a JSON content-type",
                 FIELD, [resp(200, content=b'{"data": ', headers={"content-type": "application/json"})],
                 False, detail_has="not valid JSON", note="no crash"))
    add(Scenario("201 listed as expected", "expected_status [200, 201], server returns 201",
                 dict(PLAIN, expected_status=[200, 201]), [resp(201, json={})], True))
    add(Scenario("204 listed as expected", "expected_status [204], server returns 204",
                 dict(PLAIN, expected_status=[204]), [resp(204)], True))
    add(Scenario("301 redirect to 200", "301 with Location, then 200 at the target",
                 PLAIN, [resp(301, headers={"location": "https://example.test/final"}), resp(200)],
                 True, calls=2, note="redirect followed"))
    add(Scenario("302 redirect to 200", "302 with Location, then 200 at the target",
                 PLAIN, [resp(302, headers={"location": "https://example.test/final"}), resp(200)],
                 True, calls=2, note="redirect followed"))
    for code in (400, 401, 403, 404, 405, 422):
        add(Scenario(f"{code} response", f"Server returns {code} (not in expected list)",
                     PLAIN, [resp(code, json={"message": "nope"})], False,
                     detail_has=f"HTTP {code}", note="detail includes body"))
    add(Scenario("422 expected", "expected_status [422] (intentionally invalid body check)",
                 dict(PLAIN, expected_status=[422]), [resp(422, json={"message": "invalid"})], True))
    for code in (500, 502, 503):
        add(Scenario(f"{code} response", f"Server returns {code}",
                     PLAIN, [resp(code, text="upstream error")], False, detail_has=f"HTTP {code}",
                     note="not retried"))
    add(Scenario("Timeout", "httpx.TimeoutException on both attempts",
                 PLAIN, [httpx.TimeoutException("timed out")], False, calls=2,
                 detail_has="TimeoutException", note="retried once"))
    add(Scenario("Connection error", "httpx.ConnectError on both attempts",
                 PLAIN, [httpx.ConnectError("refused")], False, calls=2,
                 detail_has="ConnectError", note="retried once"))
    add(Scenario("Transient failure then success", "ConnectError, then 200 on the retry",
                 PLAIN, [httpx.ConnectError("blip"), resp(200)], True, calls=2))
    add(Scenario("Huge error body", "500 with a 10 KB HTML body",
                 PLAIN, [resp(500, text="<p>x</p>" * 1300)], False, detail_has="...",
                 max_detail=hr.DETAIL_MAX, note="detail truncated to 160 chars"))
    return s


API_SCENARIOS = _scenarios()

# (case, condition, expected, "Class.method")
OTHER_SCENARIOS = [
    ("Disabled endpoint", "enabled: false next to a healthy endpoint",
     "Skipped, never requested, not counted as a failure", "RunChecksTests.test_disabled_endpoint_is_skipped"),
    ("One failure among several", "A healthy, B returns 500, C healthy",
     "Only B is DOWN; A and C report correctly", "RunChecksTests.test_one_failure_does_not_affect_others"),
    ("JSON path syntax", "Dotted and indexed paths such as a.b[1].c",
     "Resolves values; missing steps are reported as missing", "ConfigTests.test_json_path_syntax"),
    ("Shipped endpoints.json", "Load the real config file",
     "Pincode and /validator/submit both enabled, each with its expected-status and JSON checks", "ConfigTests.test_shipped_endpoints_config"),
    ("Subject prefix OK", "All enabled endpoints healthy", "Subject starts with [OK]",
     "ReportTests.test_subject_prefix_ok"),
    ("Subject prefix ALERT", "At least one endpoint DOWN", "Subject starts with [ALERT]",
     "ReportTests.test_subject_prefix_alert"),
    ("IST timestamp", "09:00 UTC", "Subject and text show 2026-12-02 14:30 IST",
     "ReportTests.test_ist_timestamp_format"),
    ("HTML escaping", "Error body contains a script tag", "HTML report has no raw script tag",
     "ReportTests.test_html_escapes_script"),
    ("Email path", "REPORT_TO has two recipients; fake SMTP",
     "Both recipients addressed, multipart/alternative, STARTTLS then login then send",
     "EmailTests.test_email_path"),
    ("No recipients", "REPORT_TO unset", "Report printed, SMTP never used",
     "EmailTests.test_no_recipients_prints_report"),
    ("Exit code, endpoint DOWN", "One endpoint returns 500", "Exit code 1, email still sent first",
     "ExitCodeTests.test_exit_nonzero_when_down"),
    ("Exit code, all healthy", "All endpoints healthy", "Exit code 0",
     "ExitCodeTests.test_exit_zero_when_healthy"),
    ("Exit code, email failure", "Endpoints healthy but SMTP raises", "Exit code 2",
     "ExitCodeTests.test_email_failure_gives_exit_2"),
]

MANUAL_SCENARIOS = [
    ("Manual workflow run", "Actions tab, API health check, Run workflow",
     "Run finishes; green if all healthy, red if any DOWN; email arrives either way"),
    ("Email formatting", "Open the received email in the real mail client (web and phone)",
     "[OK]/[ALERT] subject, IST time, HTML table renders, plain-text part readable"),
    ("Live pincode probe", "python health_report.py locally with no REPORT_TO",
     "Pincode shows UP with latency; submit shows SKIP"),
    ("Scheduled run", "Wait past the next :00 or :30 mark",
     "A run with event schedule appears (delays of several minutes are normal)"),
    ("Forced failure", "On a branch, break the pincode URL and run the workflow",
     "Run is red and an [ALERT] email arrives"),
    ("Submit check in first email", "Read the first real report",
     "Validator submit shows UP; if DOWN, the detail line says why and the config is tuned"),
]


def scenario_table() -> str:
    rows = ["| # | Case | Condition | Expected result | Type |", "|---|---|---|---|---|"]
    n = 0
    for s in API_SCENARIOS:
        n += 1
        expected = "Healthy" if s.healthy else "Unhealthy"
        expected += f" ({s.note})" if s.note else ""
        rows.append(f"| {n} | {s.case} | {s.condition} | {expected} | Automated |")
    for case, cond, expected, _ in OTHER_SCENARIOS:
        n += 1
        rows.append(f"| {n} | {case} | {cond} | {expected} | Automated |")
    for case, cond, expected in MANUAL_SCENARIOS:
        n += 1
        rows.append(f"| {n} | {case} | {cond} | {expected} | Manual |")
    return "\n".join(rows)


# ---------------------------------------------------------------- helpers

class FakeSMTP:
    instances: list = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.calls, self.sent = host, port, [], []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def send_message(self, msg, to_addrs=None):
        self.calls.append("send_message")
        self.sent.append((msg, to_addrs))


class ExplodingSMTP:
    def __init__(self, *args, **kwargs):
        raise OSError("smtp unreachable")


class NoSMTP:
    def __init__(self, *args, **kwargs):
        raise AssertionError("SMTP must not be used")


MAIL_ENV = {"REPORT_TO": "me@example.test, you@example.test,", "SMTP_HOST": "smtp.example.test",
            "SMTP_PORT": "2525", "SMTP_USER": "bot@example.test", "SMTP_PASS": "pw",
            "SMTP_FROM": "Health <bot@example.test>"}


def route(table):
    """Handler that answers by URL path: {path: outcome-factory}."""
    def handler(request):
        return table[request.url.path]()
    return handler


async def do_run(endpoints, handler, env=None, smtp=NoSMTP):
    out = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        code = await hr.run(endpoints, client, env or {}, smtp_factory=smtp, now=NOW,
                            retry_delay=0, out=out.append)
    return code, out


# ---------------------------------------------------------------- tests

class ApiResponseScenarios(unittest.IsolatedAsyncioTestCase):
    async def test_api_response_scenarios(self):
        for s in API_SCENARIOS:
            with self.subTest(s.case, condition=s.condition):
                seq = Sequence(*s.outcomes)
                async with httpx.AsyncClient(transport=httpx.MockTransport(seq)) as client:
                    result = await hr.check_endpoint(client, s.endpoint, retry_delay=0)
                self.assertEqual(result.ok, s.healthy, result.detail)
                self.assertEqual(seq.calls, s.calls)
                self.assertIn(s.detail_has, result.detail)
                if s.max_detail:
                    self.assertLessEqual(len(result.detail), s.max_detail)
                if s.healthy:
                    self.assertEqual(result.detail, "")
                self.assertIsNotNone(result.latency_ms)


class RunChecksTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_endpoint_is_skipped(self):
        requested = []

        def handler(request):
            requested.append(request.url.path)
            return httpx.Response(200)

        eps = [dict(PLAIN, name="on", url="https://example.test/on"),
               dict(PLAIN, name="off", url="https://example.test/off", enabled=False)]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            results = await hr.run_checks(client, eps, retry_delay=0)
        self.assertEqual(requested, ["/on"])
        self.assertTrue(results[1].skipped)
        self.assertFalse(results[1].ok)
        code, _ = await do_run(eps, handler)
        self.assertEqual(code, 0)  # skipped endpoint is not a failure

    async def test_one_failure_does_not_affect_others(self):
        eps = [dict(PLAIN, name=n, url=f"https://example.test/{n}") for n in "abc"]
        handler = route({"/a": resp(200), "/b": resp(500, text="boom"), "/c": resp(200)})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            results = await hr.run_checks(client, eps, retry_delay=0)
        self.assertEqual([r.name for r in results], ["a", "b", "c"])
        self.assertEqual([r.ok for r in results], [True, False, True])
        self.assertEqual(results[1].status, 500)


class ConfigTests(unittest.TestCase):
    def test_json_path_syntax(self):
        data = {"a": {"b": [{"c": 1}, {"c": 2}]}, "top": [10]}
        self.assertEqual(hr.json_get(data, "a.b[1].c"), 2)
        self.assertEqual(hr.json_get({"x": 1}, "x"), 1)
        self.assertEqual(hr.json_get([[5]], "[0][0]"), 5)
        self.assertIs(hr.json_get(data, "a.b[2].c"), hr._MISSING)
        self.assertIs(hr.json_get(data, "a.zzz"), hr._MISSING)
        self.assertIs(hr.json_get(data, "top.key"), hr._MISSING)

    def test_shipped_endpoints_config(self):
        eps = {e["name"]: e for e in hr.load_endpoints(ROOT / "endpoints.json")}
        pincode = next(e for e in eps.values() if "/pincode/" in e["url"])
        self.assertTrue(pincode.get("enabled", True))
        self.assertIn(200, pincode["expected_status"])
        self.assertGreaterEqual(pincode["timeout"], 10)
        self.assertLessEqual(pincode["timeout"], 15)
        self.assertEqual(len(pincode["json_check"]), 2)
        submit = next(e for e in eps.values() if e["url"].endswith("/validator/submit"))
        self.assertTrue(submit.get("enabled", True))
        self.assertEqual(submit["method"], "POST")
        self.assertEqual(len(submit["body"]), 3)
        self.assertEqual(submit["json_check"], {"path": "success", "equals": True})


def _result(ok, detail=""):
    return hr.CheckResult("svc", "https://example.test/x", ok=ok, status=200 if ok else 500,
                          latency_ms=12.3, detail=detail)


class ReportTests(unittest.IsolatedAsyncioTestCase):
    def test_subject_prefix_ok(self):
        subject, _, _ = hr.build_report([_result(True)], NOW)
        self.assertTrue(subject.startswith("[OK]"), subject)

    def test_subject_prefix_alert(self):
        subject, _, _ = hr.build_report([_result(True), _result(False, "boom")], NOW)
        self.assertTrue(subject.startswith("[ALERT]"), subject)

    def test_ist_timestamp_format(self):
        subject, text, page = hr.build_report([_result(True)], NOW)
        self.assertIn("2026-12-02 14:30 IST", subject)
        self.assertIn("2026-12-02 14:30 IST", text)
        self.assertIn("2026-12-02 14:30 IST", page)

    async def test_html_escapes_script(self):
        handler = Sequence(resp(500, text="<script>alert(1)</script>"))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await hr.check_endpoint(client, PLAIN, retry_delay=0)
        _, text, page = hr.build_report([result], NOW)
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("<script>", text)  # plain text part is not HTML


class EmailTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeSMTP.instances = []

    async def test_email_path(self):
        code, out = await do_run([PLAIN], Sequence(resp(200)), env=MAIL_ENV, smtp=FakeSMTP)
        self.assertEqual(code, 0)
        self.assertEqual(len(FakeSMTP.instances), 1)
        smtp = FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("smtp.example.test", 2525))
        self.assertEqual(smtp.calls, ["starttls", ("login", "bot@example.test", "pw"), "send_message"])
        msg, to_addrs = smtp.sent[0]
        self.assertEqual(to_addrs, ["me@example.test", "you@example.test"])
        self.assertEqual(msg["To"], "me@example.test, you@example.test")
        self.assertEqual(msg["From"], "Health <bot@example.test>")
        self.assertEqual(msg.get_content_type(), "multipart/alternative")
        self.assertTrue(msg["Subject"].startswith("[OK]"))
        self.assertEqual(msg.get_body(preferencelist=("plain",)).get_content_type(), "text/plain")
        self.assertEqual(msg.get_body(preferencelist=("html",)).get_content_type(), "text/html")

    async def test_no_recipients_prints_report(self):
        code, out = await do_run([PLAIN], Sequence(resp(200)), env={"REPORT_TO": ""}, smtp=NoSMTP)
        self.assertEqual(code, 0)
        printed = "\n".join(out)
        self.assertIn("printing report instead of emailing", printed)
        self.assertIn("[UP] plain", printed)


class ExitCodeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeSMTP.instances = []

    async def test_exit_nonzero_when_down(self):
        code, _ = await do_run([PLAIN], Sequence(resp(500, text="x")), env=MAIL_ENV, smtp=FakeSMTP)
        self.assertEqual(code, 1)
        self.assertEqual(len(FakeSMTP.instances[0].sent), 1)  # email still sent
        self.assertTrue(FakeSMTP.instances[0].sent[0][0]["Subject"].startswith("[ALERT]"))

    async def test_exit_zero_when_healthy(self):
        code, _ = await do_run([PLAIN], Sequence(resp(200)))
        self.assertEqual(code, 0)

    async def test_email_failure_gives_exit_2(self):
        code, out = await do_run([PLAIN], Sequence(resp(200)), env=MAIL_ENV, smtp=ExplodingSMTP)
        self.assertEqual(code, 2)
        self.assertIn("could not send email", "\n".join(out))


class PlanSyncTests(unittest.TestCase):
    def test_every_listed_scenario_has_a_test(self):
        for _, _, _, ref in OTHER_SCENARIOS:
            cls, method = ref.split(".")
            self.assertTrue(hasattr(globals()[cls], method), ref)

    def test_test_plan_table_is_in_sync(self):
        plan = (ROOT / "TEST_PLAN.md").read_text(encoding="utf-8")
        start, end = "<!-- scenarios:start -->", "<!-- scenarios:end -->"
        self.assertIn(start, plan)
        block = plan.split(start, 1)[1].split(end, 1)[0].strip()
        self.assertEqual(block, scenario_table(),
                         "TEST_PLAN.md table is stale: run python tests/test_health_report.py --print-table")


if __name__ == "__main__":
    if "--print-table" in sys.argv:
        print(scenario_table())
    else:
        unittest.main()
