"""Latency profiler for the public submit endpoint.

This is a measurement helper, not the capacity gate: it sends a small number
of sequential submits (concurrency 1) to establish the single-request
baseline, then a concurrent burst, and records per-request wall times.
Server-side query counts are not visible from outside the process, so the
DB round-trip analysis lives in ``docs/release-gates.md`` (capacity section)
where it is derived from reading the submit code path.

The tool refuses a non-localhost base URL unless ``--allow-remote`` is
passed. It never sends email or calls SMTP.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

import importlib.util

ROOT = Path(__file__).resolve().parents[1]

# Reuse the capacity gate's setup helpers so both tools create surveys the
# same way and share one login implementation. The module name has a hyphen
# (scripts/capacity-check.py), so it is loaded from its file path.
_spec = importlib.util.spec_from_file_location("capacity_check", ROOT / "scripts" / "capacity-check.py")
capacity_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capacity_check)

ANSWERS = capacity_check.ANSWERS
DEFAULT_BASE = capacity_check.DEFAULT_BASE
OPTIONS = capacity_check.OPTIONS
QUESTION_TYPES = capacity_check.QUESTION_TYPES
api_headers = capacity_check.api_headers
local_base = capacity_check.local_base
login = capacity_check.login
percentile = capacity_check.percentile

DEFAULT_OUTPUT = ROOT / "test-results" / "capacity" / "profile.json"
API_PREFIX = "/api/v1/survey"


def usage() -> str:
    return """Profile public submit latency against a running local survey API.

Usage:
  python scripts/profile_submit.py [options]

Options:
  --base URL          API base URL (default: http://127.0.0.1:8003)
  --survey ID         Reuse an existing published survey (else create a small one)
  --token TOKEN       API auth token (otherwise CAPACITY_USERNAME/CAPACITY_PASSWORD login)
  --questions N       Questions in the profiler survey (default: 10)
  --sequential N      Concurrency-1 submits for the baseline phase (default: 20)
  --concurrency N     Concurrent submitters for the burst phase (default: 20)
  --requests N        Total submits in the burst phase (default: 100)
  --timeout SECONDS   Per-request timeout (default: 60)
  --output PATH       JSON report path (default: test-results/capacity/profile.json)
  --allow-remote      Permit a non-localhost base URL
  --help              Show this help and exit

Environment:
  CAPACITY_USERNAME / CAPACITY_PASSWORD   Editor account for survey setup
  CAPACITY_TENANT                         Optional X-Tenant-ID override

Notes:
  - Phase 1 sends --sequential submits one at a time (single-request baseline).
  - Phase 2 sends --requests submits through --concurrency threads.
  - Each virtual respondent uses a distinct X-Forwarded-For address.
  - This is a latency profiler, not the capacity gate; the gate is
    scripts/capacity-check.py with its documented workload and budget.
"""


def parse_args(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--survey", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--questions", type=int, default=10)
    parser.add_argument("--sequential", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--allow-remote", action="store_true")
    parser.add_argument("--help", action="store_true")
    return parser.parse_args(argv)


def build_questions(count):
    questions = []
    for index in range(count):
        kind = QUESTION_TYPES[index % len(QUESTION_TYPES)]
        item = {
            "question_text": f"Profiler question {index + 1}",
            "question_type": kind,
        }
        if kind in OPTIONS:
            item["options"] = list(OPTIONS[kind])
        questions.append(item)
    return questions


def ensure_survey(base, token, tenant, timeout, survey_id=None, count=10):
    headers = api_headers(token, tenant)
    if survey_id is None:
        title = "Submit profiler " + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        response = requests.post(
            f"{base}{API_PREFIX}/surveys/",
            json={"title": title, "settings": {"language": "en"}},
            headers=headers,
            timeout=timeout,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Survey creation failed: HTTP {response.status_code} {response.text[:300]}")
        survey_id = response.json()["id"]
        response = requests.post(
            f"{base}{API_PREFIX}/surveys/{survey_id}/bulk-questions/",
            json={"questions": build_questions(count)},
            headers=headers,
            timeout=timeout,
        )
        if response.status_code not in (200, 201):
            raise RuntimeError(f"Bulk question creation failed: HTTP {response.status_code} {response.text[:300]}")
    survey = requests.get(f"{base}{API_PREFIX}/surveys/{survey_id}/", headers=headers, timeout=timeout)
    if survey.status_code != 200:
        raise RuntimeError(f"Survey lookup failed: HTTP {survey.status_code} {survey.text[:300]}")
    data = survey.json()
    if data.get("status") == "draft":
        published = requests.post(
            f"{base}{API_PREFIX}/surveys/{survey_id}/publish/", json={}, headers=headers, timeout=timeout
        )
        if published.status_code != 200:
            raise RuntimeError(f"Publish failed: HTTP {published.status_code} {published.text[:300]}")
        survey = requests.get(f"{base}{API_PREFIX}/surveys/{survey_id}/", headers=headers, timeout=timeout)
        data = survey.json()
    if data.get("status") != "active":
        raise RuntimeError(f"Survey {survey_id} is not active (status: {data.get('status')}).")
    questions = [q for section in data.get("sections", []) for q in section.get("questions", [])]
    if not questions:
        raise RuntimeError(f"Survey {survey_id} has no questions.")
    return survey_id, questions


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


def summarize(results):
    latencies = [item["ms"] for item in results if item["error"] is None]
    failures = [item for item in results if item["error"] is not None]
    return {
        "requests": len(results),
        "successes": len(latencies),
        "errors": len(failures),
        "latency_ms": {
            "min": round(min(latencies), 3) if latencies else None,
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
            "p50": round(percentile(latencies, 50), 3) if latencies else None,
            "p95": round(percentile(latencies, 95), 3) if latencies else None,
            "p99": round(percentile(latencies, 99), 3) if latencies else None,
            "max": round(max(latencies), 3) if latencies else None,
        },
        "first_ms": round(results[0]["ms"], 3) if results else None,
        "non_first_mean_ms": round(
            sum(item["ms"] for item in results[1:] if item["error"] is None) / max(1, len(results) - 1), 3
        ) if len(results) > 1 else None,
    }


def run_phase(base, survey_id, answers, requests_count, concurrency, timeout, offset=0):
    url = f"{base}{API_PREFIX}/public/surveys/{survey_id}/submit/"
    thread_state = threading.local()
    results = [None] * requests_count

    def session():
        if not hasattr(thread_state, "session"):
            thread_state.session = requests.Session()
        return thread_state.session

    def submit(index):
        index += offset
        response_id = str(uuid.uuid4())
        client = session()
        started = time.perf_counter()
        status, error = None, None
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
            if status not in (200, 201):
                error = f"HTTP {status}: {response.text[:160]}"
        except requests.RequestException as exc:
            error = str(exc)
        results[index - offset] = {"status": status, "error": error, "ms": (time.perf_counter() - started) * 1000.0}

    if concurrency == 1:
        for index in range(requests_count):
            submit(index)
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            list(pool.map(submit, range(requests_count)))
    return results


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.help:
        print(usage())
        return 0
    for name, value in (("questions", args.questions), ("sequential", args.sequential),
                        ("concurrency", args.concurrency), ("requests", args.requests)):
        if value < 1:
            print(f"--{name} must be at least 1.", file=sys.stderr)
            return 2
    base = args.base.rstrip("/")
    if not local_base(base) and not args.allow_remote:
        print(f"Refusing to run against non-localhost base {base!r}. Pass --allow-remote to override.", file=sys.stderr)
        return 2
    try:
        if args.token:
            token = args.token
            tenant = os.environ.get("CAPACITY_TENANT")
        else:
            token, tenant = login(base, args.timeout)
        survey_id, questions = ensure_survey(
            base, token, tenant, args.timeout, survey_id=args.survey, count=args.questions
        )
        answers = answers_for(questions)
        sequential_results = run_phase(base, survey_id, answers, args.sequential, 1, args.timeout)
        burst_results = run_phase(
            base, survey_id, answers, args.requests, args.concurrency, args.timeout, offset=args.sequential
        )
    except Exception as exc:  # noqa: BLE001 - surface setup errors plainly
        print(f"Profiler setup failed: {exc}", file=sys.stderr)
        return 1

    report = {
        "tool": "scripts/profile_submit.py",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workload": {
            "base_url": base,
            "survey_id": survey_id,
            "questions": len(questions),
            "answers_per_submission": len(answers),
        },
        "environment": {
            "cpu_count": os.cpu_count(),
            "python_version": platform.python_version(),
            "platform": platform.platform(),
        },
        "sequential": summarize(sequential_results),
        "concurrent": summarize(burst_results),
        "notes": [
            "Latency profiler only: per-request wall times from outside the API process.",
            "The single-request baseline is the sequential phase (concurrency 1); the first",
            "request there may include extra cost (fresh survey, cold caches), so non-first",
            "mean is reported separately.",
            "This is not the capacity gate; see scripts/capacity-check.py and",
            "docs/release-gates.md for the measured gate and its budget.",
        ],
    }
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nReport: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
