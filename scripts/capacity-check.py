"""Measure submission latency against a running local survey API.

This is a measurement tool, not a capacity claim. It creates (or reuses) a
representative 100-question survey, publishes it, fires concurrent public
submissions with unique response_ids and records p50/p95/p99 latency plus the
error rate in ``test-results/capacity/report.json``.

The tool refuses to target a non-localhost base URL unless ``--allow-remote``
is passed. It never sends email or calls SMTP.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE = "http://127.0.0.1:8003"
DEFAULT_OUTPUT = ROOT / "test-results" / "capacity" / "report.json"
API_PREFIX = "/api/v1/survey"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
QUESTION_TYPES = ["text", "single_choice", "rating", "multiple_choice", "nps", "scale"]
OPTIONS = {
    "single_choice": ["Yes", "No", "Maybe"],
    "multiple_choice": ["Alpha", "Beta", "Gamma"],
    "scale": ["Low", "Medium", "High"],
}
ANSWERS = {
    "text": "Capacity answer",
    "single_choice": "Yes",
    "multiple_choice": ["Alpha"],
    "rating": 4,
    "nps": 8,
    "scale": "Medium",
}


def usage() -> str:
    return """Measure submission latency against a running local survey API.

Usage:
  python scripts/capacity-check.py [options]

Options:
  --base URL          API base URL (default: http://127.0.0.1:8003)
  --concurrency N     Concurrent submitters (default: 20)
  --requests N        Total submissions to send (default: 200)
  --survey ID         Use an existing survey instead of creating a 100-question one
  --token TOKEN       API auth token (otherwise CAPACITY_USERNAME/CAPACITY_PASSWORD login)
  --budget-ms MS      p95 submission latency budget in milliseconds (default: 500)
  --timeout SECONDS   Per-request timeout (default: 60)
  --output PATH       JSON report path (default: test-results/capacity/report.json)
  --allow-remote      Permit a non-localhost base URL
  --save-budget-ms MS Require partial save p95 below this limit (default: 500)
  --measure-saves     Also measure partial-response session saves: create N
                      sessions and PUT partial answers at the same concurrency,
                      reporting save latency (p50/p95/p99) in the report
  --help              Show this help and exit

Environment:
  CAPACITY_USERNAME / CAPACITY_PASSWORD   Editor account for survey setup
  CAPACITY_TENANT                         Optional X-Tenant-ID override
  DATABASE_*                  Reported as environment metadata

Notes:
  - A fresh 100-question survey is created via the bulk-questions API and
    published unless --survey is supplied.
  - Each virtual respondent sends a distinct X-Forwarded-For address so the
    shared-IP submission throttle models distinct clients.
  - Submission receipts (the id the API returns) are checked for uniqueness:
    every request must produce one distinct receipt and no receipt may be
    lost or duplicated (the response_id is unique per request).
  - The report describes only the measured run; it is not a capacity guarantee.
  - Exits non-zero when p95 exceeds --budget-ms or any submission errors occur.
"""


def parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--survey", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--budget-ms", type=float, default=500.0)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--save-budget-ms", type=float, default=500.0)
    parser.add_argument("--measure-saves", action="store_true")
    parser.add_argument("--help", action="store_true")
    return parser.parse_args(argv)


def percentile(values, percent):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (percent / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def db_backend_from_env():
    return "postgresql (application configuration, not a remote probe)"


def local_base(base):
    parsed = urlparse(base)
    return parsed.scheme in ("http", "https") and parsed.hostname in LOCAL_HOSTS


def build_questions():
    questions = []
    for index in range(100):
        kind = QUESTION_TYPES[index % len(QUESTION_TYPES)]
        item = {
            "question_text": f"Capacity question {index + 1}",
            "question_type": kind,
        }
        if kind in OPTIONS:
            item["options"] = list(OPTIONS[kind])
        questions.append(item)
    return questions


def api_headers(token, tenant=None):
    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}
    if tenant:
        headers["X-Tenant-ID"] = tenant
    return headers


def login(base, timeout):
    username = os.environ.get("CAPACITY_USERNAME")
    password = os.environ.get("CAPACITY_PASSWORD")
    if not username or not password:
        raise RuntimeError(
            "Provide --token or CAPACITY_USERNAME/CAPACITY_PASSWORD for survey setup."
        )
    response = requests.post(
        f"{base}{API_PREFIX}/auth/login/",
        json={"username": username, "password": password},
        timeout=timeout,
    )
    if response.status_code != 200:
        raise RuntimeError(f"Login failed: HTTP {response.status_code} {response.text[:200]}")
    payload = response.json()
    tenants = payload.get("tenants") or []
    tenant = os.environ.get("CAPACITY_TENANT") or (tenants[0]["tenant_id"] if tenants else None)
    return payload["token"], tenant


def ensure_survey(base, token, tenant, timeout, survey_id=None):
    headers = api_headers(token, tenant)
    created = False
    if survey_id is None:
        title = "Capacity check " + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        response = requests.post(
            f"{base}{API_PREFIX}/surveys/",
            json={"title": title, "settings": {"language": "en"}},
            headers=headers,
            timeout=timeout,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Survey creation failed: HTTP {response.status_code} {response.text[:300]}")
        survey_id = response.json()["id"]
        created = True
        response = requests.post(
            f"{base}{API_PREFIX}/surveys/{survey_id}/bulk-questions/",
            json={"questions": build_questions()},
            headers=headers,
            timeout=timeout,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Bulk question creation failed: HTTP {response.status_code} {response.text[:300]}")
    survey = requests.get(
        f"{base}{API_PREFIX}/surveys/{survey_id}/", headers=headers, timeout=timeout
    )
    if survey.status_code != 200:
        raise RuntimeError(f"Survey lookup failed: HTTP {survey.status_code} {survey.text[:300]}")
    data = survey.json()
    if data.get("status") == "draft":
        published = requests.post(
            f"{base}{API_PREFIX}/surveys/{survey_id}/publish/",
            json={},
            headers=headers,
            timeout=timeout,
        )
        if published.status_code != 200:
            raise RuntimeError(f"Publish failed: HTTP {published.status_code} {published.text[:300]}")
        survey = requests.get(
            f"{base}{API_PREFIX}/surveys/{survey_id}/", headers=headers, timeout=timeout
        )
        data = survey.json()
    if data.get("status") != "active":
        raise RuntimeError(f"Survey {survey_id} is not active (status: {data.get('status')}).")
    questions = [question for section in data.get("sections", []) for question in section.get("questions", [])]
    if not questions:
        raise RuntimeError(f"Survey {survey_id} has no questions.")
    return survey_id, questions, created


def answers_for(questions):
    answers = []
    for question in questions:
        kind = question.get("question_type")
        value = ANSWERS.get(kind)
        if kind in ("single_choice", "scale"):
            options = question.get("options") or []
            if options and value not in options:
                value = options[0]
        if kind == "multiple_choice":
            options = question.get("options") or []
            value = [options[0]] if options else value
        if value is None:
            continue
        answers.append({"question": question["id"], "value": value})
    return answers


def run_submissions(base, survey_id, answers, requests_count, concurrency, timeout):
    url = f"{base}{API_PREFIX}/public/surveys/{survey_id}/submit/"
    thread_state = threading.local()
    results = [None] * requests_count

    def session():
        if not hasattr(thread_state, "session"):
            thread_state.session = requests.Session()
        return thread_state.session

    def submit(index):
        response_id = str(uuid.uuid4())
        client = session()
        started = time.perf_counter()
        status = None
        error = None
        receipt = None
        try:
            response = client.post(
                url,
                json={"response_id": response_id, "answers": answers},
                headers={
                    "Content-Type": "application/json",
                    "X-Forwarded-For": f"10.{(index >> 16) & 255}.{(index >> 8) & 255}.{index & 255}",
                },
                timeout=timeout,
            )
            status = response.status_code
            if status in (200, 201):
                try:
                    receipt = response.json().get("id")
                except ValueError:
                    receipt = None
            if status not in (200, 201):
                error = f"HTTP {status}: {response.text[:160]}"
        except requests.RequestException as exc:
            error = str(exc)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        results[index] = {"status": status, "error": error, "ms": elapsed_ms, "receipt": receipt}

    started_wall = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(submit, range(requests_count)))
    wall_seconds = time.perf_counter() - started_wall
    return results, wall_seconds


def run_session_saves(base, survey_id, answers, requests_count, concurrency, timeout):
    """Create partial-response sessions and PUT partial answers (additive
    instrumentation, only run with --measure-saves). Each virtual respondent
    starts one session and saves one partial answer page, so the measured
    latency is the session-create + save pair as respondents experience it."""
    sessions_url = f"{base}{API_PREFIX}/public/surveys/{survey_id}/sessions/"
    thread_state = threading.local()
    results = [None] * requests_count

    def session():
        if not hasattr(thread_state, "session"):
            thread_state.session = requests.Session()
        return thread_state.session

    def save(index):
        response_id = str(uuid.uuid4())
        client = session()
        headers = {
            "Content-Type": "application/json",
            "X-Forwarded-For": f"10.{(index >> 16) & 255}.{(index >> 8) & 255}.{index & 255}",
        }
        started = time.perf_counter()
        status, error = None, None
        try:
            created = client.post(
                sessions_url, json={"response_id": response_id, "consent": True},
                headers=headers, timeout=timeout,
            )
            status = created.status_code
            if status == 201:
                resume_token = created.json().get("resume_token")
                partial = {str(row["question"]): row["value"] for row in answers[:10]}
                saved = client.put(
                    f"{sessions_url}{response_id}/",
                    json={"answers": partial, "page": 1},
                    headers={**headers, "X-Resume-Token": resume_token},
                    timeout=timeout,
                )
                status = saved.status_code
                if saved.status_code not in (200, 201):
                    error = f"HTTP {saved.status_code}: {saved.text[:160]}"
            elif status not in (200, 201):
                error = f"HTTP {status}: {created.text[:160]}"
        except requests.RequestException as exc:
            error = str(exc)
        results[index] = {
            "status": status, "error": error,
            "ms": (time.perf_counter() - started) * 1000.0,
        }

    started_wall = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(save, range(requests_count)))
    wall_seconds = time.perf_counter() - started_wall
    return results, wall_seconds


def save_gate(latencies, expected, budget):
    p95 = percentile(latencies, 95)
    return (len(latencies) == expected and p95 is not None
            and math.isfinite(budget) and 0 <= p95 < budget)


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.help:
        print(usage())
        return 0
    if args.concurrency < 1 or args.requests < 1:
        print("--concurrency and --requests must be at least 1.", file=sys.stderr)
        return 2
    base = args.base.rstrip("/")
    if not local_base(base) and not args.allow_remote:
        print(
            f"Refusing to run against non-localhost base {base!r}. Pass --allow-remote to override.",
            file=sys.stderr,
        )
        return 2
    try:
        if args.token:
            token = args.token
            tenant = os.environ.get("CAPACITY_TENANT")
        else:
            token, tenant = login(base, args.timeout)
        survey_id, questions, created = ensure_survey(
            base, token, tenant, args.timeout, survey_id=args.survey
        )
        answers = answers_for(questions)
        results, wall_seconds = run_submissions(
            base, survey_id, answers, args.requests, args.concurrency, args.timeout
        )
        save_results = None
        save_wall_seconds = None
        if args.measure_saves:
            save_results, save_wall_seconds = run_session_saves(
                base, survey_id, answers, args.requests, args.concurrency, args.timeout
            )
    except Exception as exc:  # noqa: BLE001 - surface setup errors plainly
        print(f"Capacity check setup failed: {exc}", file=sys.stderr)
        return 1

    latencies = [item["ms"] for item in results if item["error"] is None]
    failures = [item for item in results if item["error"] is not None]
    status_counts = {}
    for item in results:
        key = str(item["status"]) if item["status"] is not None else "exception"
        status_counts[key] = status_counts.get(key, 0) + 1
    error_rate = len(failures) / len(results) if results else 0.0
    # Receipt integrity: every successful submit must return one distinct
    # submission id. A missing or duplicated receipt means a lost or doubled
    # submission even when the HTTP status was 2xx.
    receipts = [item["receipt"] for item in results if item["error"] is None]
    unique_receipts = len(set(receipts))
    duplicate_receipts = len(receipts) - unique_receipts
    missing_receipts = sum(1 for item in receipts if item is None)
    receipts_ok = (
        len(receipts) == len(results)
        and unique_receipts == len(receipts)
        and missing_receipts == 0
    )
    p50 = percentile(latencies, 50)
    p95 = percentile(latencies, 95)
    p99 = percentile(latencies, 99)
    budget_passed = p95 is not None and p95 <= args.budget_ms and not failures and receipts_ok
    report = {
        "tool": "scripts/capacity-check.py",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workload": {
            "base_url": base,
            "survey_id": survey_id,
            "survey_created": created,
            "questions": len(questions),
            "answers_per_submission": len(answers),
            "requests": args.requests,
            "concurrency": args.concurrency,
            "timeout_seconds": args.timeout,
            "throttle_model": "unique X-Forwarded-For address per virtual respondent",
            "budget_ms_p95": args.budget_ms,
        },
        "environment": {
            "cpu_count": os.cpu_count(),
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "db_backend": db_backend_from_env(),
            "database_name_env": os.environ.get("DATABASE_NAME"),
        },
        "measured": {
            "requests": len(results),
            "successes": len(latencies),
            "errors": len(failures),
            "error_rate": round(error_rate, 6),
            "status_counts": status_counts,
            "wall_seconds": round(wall_seconds, 3),
            "throughput_per_second": round(len(results) / wall_seconds, 3) if wall_seconds > 0 else None,
            "receipts": {
                "returned": len(receipts),
                "unique": unique_receipts,
                "duplicates": duplicate_receipts,
                "missing": missing_receipts,
                "intact": receipts_ok,
            },
            "latency_ms": {
                "min": round(min(latencies), 3) if latencies else None,
                "mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
                "p50": round(p50, 3) if p50 is not None else None,
                "p95": round(p95, 3) if p95 is not None else None,
                "p99": round(p99, 3) if p99 is not None else None,
                "max": round(max(latencies), 3) if latencies else None,
            },
        },
        "budget": {
            "p95_ms": args.budget_ms,
            "error_budget": 0,
            "passed": budget_passed,
        },
        "notes": [
            "These numbers describe this single run on the machine that executed the script; they are not a capacity guarantee.",
            "Publish the run's environment and commit with any capacity claim.",
        ],
    }
    if args.measure_saves and save_results is not None:
        save_latencies = [item["ms"] for item in save_results if item["error"] is None]
        save_failures = [item for item in save_results if item["error"] is not None]
        saves_ok = save_gate(save_latencies, args.requests, args.save_budget_ms) and not save_failures
        budget_passed = budget_passed and saves_ok
        report["budget"]["passed"] = budget_passed
        report["partial_saves"] = {
            "budget_ms_p95_exclusive": args.save_budget_ms,
            "passed": saves_ok,
            "requests": len(save_results),
            "errors": len(save_failures),
            "wall_seconds": round(save_wall_seconds, 3),
            "latency_ms": {
                "min": round(min(save_latencies), 3) if save_latencies else None,
                "mean": round(sum(save_latencies) / len(save_latencies), 3) if save_latencies else None,
                "p50": round(percentile(save_latencies, 50), 3) if save_latencies else None,
                "p95": round(percentile(save_latencies, 95), 3) if save_latencies else None,
                "p99": round(percentile(save_latencies, 99), 3) if save_latencies else None,
                "max": round(max(save_latencies), 3) if save_latencies else None,
            },
            "note": "Each save request is a session create plus one partial-answer PUT (10 answers).",
        }
    if status_counts.get("429"):
        report["notes"].append(
            "HTTP 429 responses were returned by the submission throttle; raise or disable the throttle for measurement runs."
        )
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nReport: {output}")
    return 0 if budget_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
