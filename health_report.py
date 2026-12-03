"""API health check: call endpoints concurrently, build a report, email it.

Run locally:  python health_report.py            (prints the report if REPORT_TO is unset)
Scheduled by: .github/workflows/api-health.yml
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import re
import smtplib
import ssl
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_TIMEOUT = 10.0  # seconds, per request; override per endpoint with "timeout"
DETAIL_MAX = 160  # max characters of error detail shown in the report
RETRY_DELAY = 1.0  # seconds to wait before the single retry


@dataclass
class CheckResult:
    name: str
    url: str
    method: str = "GET"
    ok: bool = False
    skipped: bool = False
    status: int | None = None
    latency_ms: float | None = None
    detail: str = ""


# ---------------------------------------------------------------- config

def load_endpoints(path) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a JSON list of endpoints")
    for i, ep in enumerate(data):
        if not isinstance(ep, dict) or not ep.get("name") or not ep.get("url"):
            raise ValueError(f"{path}: endpoint #{i} needs at least 'name' and 'url'")
    return data


# ---------------------------------------------------------------- checks

def truncate(text, limit: int = DETAIL_MAX) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


_TOKEN = re.compile(r"\[(\d+)\]|([^.\[\]]+)")
_MISSING = object()


def json_get(data, path: str):
    """Follow a dotted/indexed path such as '[0].PostOffice' or 'data.items[2].id'."""
    for index, key in _TOKEN.findall(path):
        if index != "":
            if not isinstance(data, list) or int(index) >= len(data):
                return _MISSING
            data = data[int(index)]
        else:
            if not isinstance(data, dict) or key not in data:
                return _MISSING
            data = data[key]
    return data


def json_check_failure(body, checks) -> str | None:
    """Return a failure reason, or None if every configured check passes.

    A check is {"path": ..., "equals": ...} and/or {"path": ..., "non_empty_list": true};
    with neither, the path just has to exist. `checks` may be one check or a list.
    """
    if isinstance(checks, dict):
        checks = [checks]
    for check in checks:
        path = check["path"]
        value = json_get(body, path)
        if value is _MISSING:
            return f"JSON check failed: {path} not found"
        if "equals" in check and value != check["equals"]:
            return f"JSON check failed: {path} is {value!r}, expected {check['equals']!r}"
        if check.get("non_empty_list") and not (isinstance(value, list) and value):
            return f"JSON check failed: {path} is not a non-empty list"
    return None


async def check_endpoint(client: httpx.AsyncClient, endpoint: dict,
                         retry_delay: float = RETRY_DELAY) -> CheckResult:
    result = CheckResult(endpoint["name"], endpoint["url"], endpoint.get("method", "GET").upper())
    timeout = endpoint.get("timeout", DEFAULT_TIMEOUT)
    response = None

    for attempt in (1, 2):
        start = time.perf_counter()
        try:
            response = await client.request(
                result.method, result.url,
                headers=endpoint.get("headers"), json=endpoint.get("body"),
                timeout=timeout, follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            result.latency_ms = (time.perf_counter() - start) * 1000
            message = type(exc).__name__ + (f": {exc}" if str(exc) else "")
            # Retry once, but only for transport errors/timeouts.
            if isinstance(exc, httpx.TransportError) and attempt == 1:
                await asyncio.sleep(retry_delay)
                continue
            suffix = " (after retry)" if attempt == 2 else ""
            result.detail = truncate(message + suffix)
            return result
        result.latency_ms = (time.perf_counter() - start) * 1000
        break

    result.status = response.status_code
    expected = endpoint.get("expected_status")
    if isinstance(expected, int):
        expected = [expected]
    status_ok = response.status_code in expected if expected else 200 <= response.status_code < 300
    if not status_ok:
        result.detail = truncate(f"HTTP {response.status_code}: {response.text}")
        return result

    checks = endpoint.get("json_check")
    if checks:
        try:
            body = response.json()
        except ValueError:
            result.detail = truncate(f"Body is not valid JSON: {response.text}")
            return result
        failure = json_check_failure(body, checks)
        if failure:
            result.detail = truncate(failure)
            return result

    result.ok = True
    return result


async def run_checks(client: httpx.AsyncClient, endpoints: list[dict],
                     retry_delay: float = RETRY_DELAY) -> list[CheckResult]:
    enabled = [e for e in endpoints if e.get("enabled", True)]
    outcomes = iter(await asyncio.gather(
        *(check_endpoint(client, e, retry_delay) for e in enabled), return_exceptions=True))
    results = []
    for e in endpoints:
        if not e.get("enabled", True):
            results.append(CheckResult(e["name"], e["url"], e.get("method", "GET").upper(),
                                       skipped=True, detail="disabled"))
            continue
        outcome = next(outcomes)
        if isinstance(outcome, BaseException):  # safety net: never lose the whole batch
            outcome = CheckResult(e["name"], e["url"], e.get("method", "GET").upper(),
                                  detail=truncate(f"Unexpected {type(outcome).__name__}: {outcome}"))
        results.append(outcome)
    return results


# ---------------------------------------------------------------- report

def _latency(r: CheckResult) -> str:
    return f"{r.latency_ms:.0f} ms" if r.latency_ms is not None else "-"


def build_report(results: list[CheckResult], now: datetime) -> tuple[str, str, str]:
    """Return (subject, plain_text, html)."""
    stamp = now.astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
    active = [r for r in results if not r.skipped]
    down = [r for r in active if not r.ok]
    tag = "ALERT" if down else "OK"
    summary = f"{len(active) - len(down)}/{len(active)} endpoints up"
    subject = f"[{tag}] API health {stamp} - {summary}"

    lines = [f"API health report - {stamp}", summary, ""]
    rows = []
    for r in results:
        state = "SKIP" if r.skipped else ("UP" if r.ok else "DOWN")
        status = str(r.status) if r.status is not None else "-"
        lines.append(f"[{state}] {r.name}")
        lines.append(f"       {r.method} {r.url}")
        if not r.skipped:
            lines.append(f"       status: {status}   latency: {_latency(r)}")
        if r.detail:
            lines.append(f"       detail: {r.detail}")
        color = {"UP": "#1a7f37", "DOWN": "#cf222e", "SKIP": "#6e7781"}[state]
        rows.append(
            "<tr>"
            f"<td style='color:{color};font-weight:bold'>{state}</td>"
            f"<td>{html.escape(r.name)}<br><small>{html.escape(r.method)} {html.escape(r.url)}</small></td>"
            f"<td>{html.escape(status)}</td><td>{html.escape(_latency(r))}</td>"
            f"<td>{html.escape(r.detail)}</td></tr>")
    text = "\n".join(lines) + "\n"
    page = (
        "<html><body style='font-family:Arial,sans-serif'>"
        f"<h2>[{tag}] API health report</h2><p>{html.escape(stamp)} &mdash; {html.escape(summary)}</p>"
        "<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse'>"
        "<tr><th>State</th><th>Endpoint</th><th>HTTP</th><th>Latency</th><th>Detail</th></tr>"
        + "".join(rows) + "</table></body></html>")
    return subject, text, page


# ---------------------------------------------------------------- email

def parse_recipients(raw: str | None) -> list[str]:
    return [a.strip() for a in (raw or "").split(",") if a.strip()]


def send_email(subject, text, html_body, recipients, env, smtp_factory=smtplib.SMTP) -> None:
    host = env.get("SMTP_HOST")
    if not host:
        raise ValueError("SMTP_HOST is not set")
    port = int(env.get("SMTP_PORT") or 587)
    user = env.get("SMTP_USER")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = env.get("SMTP_FROM") or user
    msg["To"] = ", ".join(recipients)
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")  # -> multipart/alternative
    with smtp_factory(host, port, timeout=30) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        if user:
            smtp.login(user, env.get("SMTP_PASS") or "")
        smtp.send_message(msg, to_addrs=recipients)


# ---------------------------------------------------------------- entry points

async def run(endpoints, client, env, smtp_factory=smtplib.SMTP, now=None,
              retry_delay: float = RETRY_DELAY, out=print) -> int:
    """Check, report, email. Returns the process exit code (0 ok, 1 an endpoint is DOWN, 2 email failed)."""
    results = await run_checks(client, endpoints, retry_delay)
    subject, text, html_body = build_report(results, now or datetime.now(IST))
    out(subject)

    email_failed = False
    recipients = parse_recipients(env.get("REPORT_TO"))
    if recipients:
        try:
            send_email(subject, text, html_body, recipients, env, smtp_factory)
            out(f"Report emailed to {len(recipients)} recipient(s).")
        except (OSError, ValueError) as exc:  # smtplib.SMTPException is an OSError
            email_failed = True
            out(f"ERROR: could not send email: {type(exc).__name__}: {exc}")
    else:
        out("REPORT_TO not set - printing report instead of emailing.\n")
        out(text)

    if any(not r.ok for r in results if not r.skipped):
        return 1
    return 2 if email_failed else 0


async def _amain(endpoints_path, env) -> int:
    endpoints = load_endpoints(endpoints_path)
    async with httpx.AsyncClient() as client:
        return await run(endpoints, client, env)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--endpoints", default=Path(__file__).with_name("endpoints.json"))
    args = parser.parse_args(argv)
    return asyncio.run(_amain(args.endpoints, os.environ))


if __name__ == "__main__":
    sys.exit(main())
