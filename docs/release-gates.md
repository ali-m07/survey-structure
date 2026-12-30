# Release gates

This checklist records what can be reproduced locally today and what still
depends on external staging prerequisites. It does not claim capacity numbers
that have not been measured on the target environment.

## 1. Reproducible local checks

| Gate | Command | Status |
| --- | --- | --- |
| Locales | `python scripts/check-locales.py` | Available locally and in CI (`localization` job) |
| Backend | `python scripts/run-tests.py --suite backend` | Available locally and in CI (`survey-api`, `migrations` jobs) |
| Frontend types | `cd frontend && npx tsc --noEmit` | Available locally; CI runs `python scripts/run-tests.py --suite frontend` (build + type check) |
| Browser regression | `python scripts/run-tests.py --suite browser` | Available locally and in CI (`browser` job); requires running web + API and `E2E_USERNAME`/`E2E_PASSWORD` |
| Accessibility smoke | `python scripts/run-tests.py --suite accessibility` | Available locally and in CI (`accessibility` job); requires running web + API |
| Capacity measurement | `python scripts/capacity-check.py ...` | Manual only, not in CI; requires a running local API. Status: **not measured** unless a run report exists under `test-results/capacity/` |

Backend suite notes: `--suite backend` runs `manage.py check`,
`makemigrations --check --dry-run` and the survey test suite against SQLite by
default. Use `--postgres` with `DATABASE_*` configured to run against
PostgreSQL's separate test database.

Frontend suite notes: `--suite frontend` runs `npm run build` and
`npm exec -- tsc --noEmit`; the lightweight `npx tsc --noEmit` check is enough
for a quick type check when Next route types are already generated.

### Accessibility smoke checks

Run against an already running web server (and API for the authenticated
route):

```powershell
cd frontend
$env:E2E_BASE_URL = 'http://127.0.0.1:3000'
$env:E2E_USERNAME = '<editor account>'
$env:E2E_PASSWORD = '<password>'
node ../scripts/accessibility-check.cjs
```

From the repository root the script can also be invoked directly
(`node scripts/accessibility-check.cjs`); Playwright resolves from
`frontend/node_modules`. If the bundled Chromium revision is not installed
locally, set `E2E_CHANNEL=chrome` to use an installed Chrome. Configuration can
be checked without a server:

```powershell
node scripts/accessibility-check.cjs --help
node scripts/accessibility-check.cjs --dry-run
```

Coverage per page (`/<locale>`, `/<locale>/login`, `/<locale>/surveys` for
`fa`, `en`, `fr`; viewports `390x844` and `1366x768`; with and without
`prefers-reduced-motion: reduce`):

- no horizontal overflow (`scrollWidth <= innerWidth + 1`)
- every visible interactive control (`button`, `a`, `input`, `select`,
  `textarea`) has an accessible name
- images have `alt` attributes
- form controls have labels
- `html` `lang` and `dir` match the locale (`fa` = `rtl`, `en`/`fr` = `ltr`)
- no duplicate element ids
- no console errors or page errors

Reports are written to `test-results/accessibility/report.json` and
`test-results/accessibility/report.md`; failures also capture screenshots. The
script exits non-zero on any violation or error. Without `E2E_USERNAME` and
`E2E_PASSWORD` the authenticated `/surveys` route is skipped and listed in the
report.

### Capacity measurement

Local Docker run on 2026-12-30 with PostgreSQL and 20 concurrent clients:
200 of 200 submissions succeeded, with 100 answers per submission. The p95
was 2,424 ms against a 1,000 ms budget. This gate remains open for staging.

Run only when explicitly selected; it is not part of CI or `--suite all`.
It targets a running local API (default `http://127.0.0.1:8003`) and refuses a
non-localhost base URL unless `--allow-remote` is passed:

```powershell
$env:CAPACITY_USERNAME = '<editor account>'
$env:CAPACITY_PASSWORD = '<password>'
python scripts/capacity-check.py --base http://127.0.0.1:8003 `
  --concurrency 20 --requests 200 --budget-ms 500
```

The script logs in (or accepts `--token`), creates a representative
100-question survey through the bulk-questions API and publishes it (or uses
`--survey <id>`), then sends concurrent public submissions with unique
`response_id`s via a `ThreadPoolExecutor`. Each virtual respondent uses a
distinct `X-Forwarded-For` address so the shared-IP submission throttle models
distinct clients. It measures p50/p95/p99 latency and error rate, writes
`test-results/capacity/report.json` with the workload, environment (CPU count,
Python version, DB backend from env) and measured values, and exits non-zero
when p95 exceeds `--budget-ms` or any error occurs. No email or SMTP call is
made.

Budgets and status:

- p95 public submission latency target: **< 500 ms** (local measurement only).
- Error budget: **0 errors** in the measured run.
- Measured result on this machine: **not measured** unless a report exists in
  `test-results/capacity/report.json`. Any recorded number describes that
  single run and environment only; do not treat it as a capacity guarantee.

## 2. Staging prerequisites (pending external)

These items are not available in the repository and are blocked on an external
deployment target:

- Staging server provisioned and reachable — **pending external prerequisite**
- Staging domain name configured — **pending external prerequisite**
- HTTPS certificate and `Caddyfile` email/domain settings — **pending external prerequisite**
- Real SMTP delivery destination configured and verified — **pending external prerequisite**
- Webhook test destination configured and delivery verified — **pending external prerequisite**

Until these exist, create/publish/respond/report against real staging services
and the recorded-commit release evidence remain open.

## 3. Backup, restore and rollback

- Database/media backup: `scripts/backup-survey.ps1`
- Restore (requires `-ConfirmOverwrite`; overwrites the database): `scripts/restore-survey.ps1`
- Isolated database restore check: `scripts/verify-survey-backup.ps1`. The local
  drill restored 49 migration records into a temporary database.
- Application rollback (migrations are not reversed): `scripts/rollback-survey.ps1`
- Local deployment validation record: `deployment/VALIDATION.md`
- Operating instructions: `RUNBOOK.md`

The dated record in `deployment/VALIDATION.md` still matches the referenced
files (`docker-compose.yml`, `deployment/Caddyfile`, `RUNBOOK.md` and the
backup/restore/rollback scripts). Its HTTPS/staging statements remain true:
HTTPS has not been deployed on a public server, and domain, server and
certificate email are still external prerequisites. Verify backup/restore and
migration rollback compatibility again in staging before a production release.

## 4. Accessibility known limitations

The accessibility script is a smoke check, not a full WCAG audit:

- It does not run a rules engine (no axe or similar); checks are limited to
  overflow, accessible names, labels, image `alt`, `lang`/`dir`, duplicate ids
  and console errors.
- It does not perform screen-reader testing, full keyboard traversal,
  focus-order checks, colour-contrast checks or ARIA state validation.
- Controls that are not rendered/visible (for example `sr-only` inputs) are
  not evaluated as interactive controls, though their labels are still
  required when they are form controls.
- The authenticated `/surveys` route depends on the provided editor account;
  it is skipped when credentials are absent.
- Console errors can include environment-specific resource failures; review
  the report details before treating them as product defects.
- The public home, login and survey-list routes are covered; the survey runner,
  builder and analytics pages are not part of this smoke matrix.

### Observed local findings (2026-12-30, local run)

A local run against `http://127.0.0.1:3000` (production build, Chrome) passed
all DOM checks on all 36 page/viewport/motion combinations (no overflow,
missing names, unlabeled controls, missing `alt`, duplicate ids or
`lang`/`dir` mismatches). Two console-error findings were raised and fixed:

- Public pages (`/<locale>/` and `/<locale>/login`) raised React hydration
  errors (`#425`, `#418`, `#423`) when `prefers-reduced-motion: reduce` was
  emulated. `frontend/src/components/SurveyScene.tsx` read
  `window.matchMedia("(prefers-reduced-motion: reduce)")` during render, so
  the client output differed from the server HTML. Fixed: the initial state
  is hydration-safe and the reduced-motion preference is applied in the
  effect after mount.
- `/favicon.ico` returned 404 and was logged as a console error on the public
  home page. Fixed: `frontend/public/favicon.svg` is linked from
  `frontend/src/pages/_document.tsx`.

Re-run after rebuilding the Docker web image (commit 16405ba) against the
rebuilt stack: `Checks: 36, DOM violations: 0, console errors: 0` — the gate is
green locally. Report: `test-results/accessibility/report.md`. Capacity is
still not measured.

The authenticated `/<locale>/surveys` route passed all checks in both motion
modes.

## Evaluation demo (180/360) local run

Seed an isolated demo organization and set an ephemeral password for its users
(never commit the password):

```powershell
docker compose --env-file deployment/.env.local exec -T -e EVALUATION_DEMO=1 -e EVALUATION_DEMO_PASSWORD=<ephemeral> api python manage.py seed_evaluation_demo
# optional token URLs for the public task API (local only):
docker compose --env-file deployment/.env.local exec -T -e EVALUATION_DEMO=1 -e EVALUATION_DEMO_PASSWORD=<ephemeral> api python manage.py seed_evaluation_demo --show-tokens
```

Demo accounts: `demo_lead` (organization admin, creates and releases cycles), `demo_employee` (subject), `demo_manager`, `demo_peer1..3`, `demo_report1..3`, `demo_reviewer` (independent reviewer), `demo_cycle_manager`. Tenant `demo-eval`.

Browser check: `EVALUATION_DEMO_API=http://127.0.0.1:8003 EVALUATION_DEMO_PASSWORD=<ephemeral> E2E_BASE_URL=http://localhost:3000 E2E_CHANNEL=chrome node frontend/tests/evaluations.cjs` walks 180 create → self 4 / manager 3 → compute → approve → release → report 4/3/1 → goal → revoke.
