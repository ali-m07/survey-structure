# Porsnama — Survey Structure

A survey platform with a Next.js interface and a Django REST Framework API. The project is organized into eight development phases and four rollout stages.

## Project status

The initial implementation of all eight development phases is complete and has been integrated and run locally. The changes have been pushed to `main`. External deployment is still pending. This milestone does not represent full QuestionPro feature parity or verified production capacity.

Older reports labeled “100% complete” or “production ready” are not validation of the current version. Refer to the [implementation report](IMPLEMENTATION_PROGRESS.md) for verified results and limitations, and the [implementation plan](IMPLEMENTATION_PLAN.md) for the original scope and acceptance criteria.

## User journey

1. An administrator signs into their organization and creates a draft survey.
2. They configure sections, questions, options, and display logic, then preview the survey.
3. They publish the prepared survey and distribute a public link or individual invitations.
4. Respondents submit answers through the public survey page.
5. The administrator reviews and exports their organization's responses and reports.

## Repository structure

- `frontend/`: administration interface, survey builder, and respondent interface.
- `services/3-survey_engine_service/`: survey models, permissions, API, and survey logic.
- `scripts/`: local startup and test runners.
- `deployment/` and `docker-compose.yml`: standalone product deployment.
- `.github/workflows/survey-platform.yml`: backend checks and frontend build checks.
- Other `services/`: the original broader platform structure; not all services are needed to run the core survey product.

## Setup and deployment

Installation, administrator creation, local startup, Docker, backups, and deployment instructions are documented in the [runbook](RUNBOOK.md). External deployment requires a target server, domain, and environment configuration.

Environment settings and secrets are stored in local files and excluded from the repository. Example configuration files document variable names only.

## API contract

Base path: `/api/v1/survey/`.

Administrative endpoints use token authentication and organization membership. Public survey submissions have a separate route. Published survey structures remain immutable; structural changes require a new draft.

## Development workflow

Each independent change is recorded in its own commit. Backend, frontend, and deployment work have separate owners; the coordinating agent handles integration and progress reporting. Phase completion is reported against its acceptance criteria, with any remaining limitations documented.

## Test runner

Run all survey checks from the repository root:

```powershell
python scripts/run-tests.py
# Windows shortcut:
./scripts/test.ps1
```

Use `--install` on first setup to install Python requirements and locked npm dependencies. Select one part with `--suite backend` or `--suite frontend`. `make test` runs the same runner.

The backend checks Django configuration, missing migrations, and survey tests using a dedicated PostgreSQL test database. Docker Compose provisions PostgreSQL 16. For native development and tests, configure DATABASE_HOST, DATABASE_PORT, DATABASE_NAME, DATABASE_USER and DATABASE_PASSWORD for an isolated local PostgreSQL instance. Django tests require permission to create a test database. Existing db.sqlite3 files are ignored and never imported automatically. The frontend runs a production build (including Next lint checks) and TypeScript checks. Frontend checks write build output, so stop a local frontend development server before running them. The runner returns a nonzero exit code on failure and writes logs and `summary.json` under ignored `test-results/<suite>/`.

GitHub Actions runs the two suites in parallel on pushes and relevant pull requests. It also supports manual runs through **Actions → Survey platform checks → Run workflow** and uploads the reports even when checks fail. The latest local run passed all 16 backend tests, configuration and migration checks, the frontend build, and TypeScript checks. The online Actions result has not yet been verified.

## Porsnama public website and account access

The project now uses the brand **Porsnama / پرس‌نما**. Public routes are `/` (landing page), `/product` (product introduction), `/about` (about the product), and `/login` (one account login). The landing and login pages include interactive CSS 3D questionnaire previews with reduced-motion support. Preview answers are illustrative and never submitted.

Successful login opens `/workspace`. Organization memberships returned by the server determine the active organization and role: administrators manage team access; administrators and editors can create and edit surveys; viewers have read access. The browser guards protected routes and hides actions that the current role cannot perform; existing API permissions remain authoritative. Organization switching is limited to the account's returned memberships. Accounts without memberships receive an access explanation. Public survey participation remains available without administrative login.

Vazirmatn fonts are served locally; their SIL Open Font License is included under `frontend/public/fonts/OFL.txt`. No public registration or external identity provider is configured.

## Three-language interface and motion

Porsnama uses i18next and react-i18next with separate `public`, `app`, `survey`, and `scene` translation namespaces for Persian (`fa`), English (`en`), and French (`fr`). Next.js locale routes preserve the selected language across navigation and reloads; the language selector also stores a `NEXT_LOCALE` preference cookie. Persian uses RTL, while English and French use LTR. Public page metadata and document language are localized. Survey titles, authored questions, options, and responses remain original content.

Public examples: `/fa`, `/en`, `/fr`. The shared language selector is available in public navigation, login, the workspace, and public survey chrome. The survey list supports text search and eight-item pagination; reports use real survey report destinations and eight-item pagination.

The questionnaire sheets automatically move through a continuous seven-second depth cycle; the orbit rotates continuously. Pause/play is available, and reduced-motion preferences pause the default scene. Pointer tilt composes with the automatic animation. All language variants share adaptive layouts; fixed UI strings live in `frontend/src/i18n/locales/`.

## Roadmap delivery (2026-12-30)

The roadmap issues are tracked on GitHub (#1–#21). See [ROADMAP.md](ROADMAP.md) for the current delivery status of each issue, the API contracts added, and the remaining open items.

Key additions in this delivery:

- **Revisions and optimistic writes (#4):** `Survey.revision` / `published_revision`, immutable `SurveyRevision` snapshots on publish, `If-Match` or `expected_revision` token checks returning 409 `revision_conflict`, revision history and restore-as-new-draft endpoints, builder conflict panel and history panel.
- **Atomic ordering (#5):** `POST surveys/{id}/reorder/` plus outline drag handles, keyboard moves, bounded undo/redo and searchable navigation in the builder.
- **Option identity (#2):** `Answer.selected_option_ids` keeps stable UUIDs for choice answers; analytics and exports stay stable across option renames.
- **Rich text (#6) and CSV import (#7):** `RichQuestionEditor` (Visual/HTML tabs, toolbar, piping picker, preview) and a CSV import wizard with column mapping and editable review.
- **Question bank and starter gallery (#8):** `QuestionBankItem`, per-user favorites, `insert-bank/` with reference remapping, and four curated starter sets in fa/en/fr.
- **Authored translations (#9):** `settings.required_languages` publish check, per-locale completeness and localized export via `?locale=`.
- **Theme studio and partial responses (#10, #11):** validated `settings.theme` with CSS-variable theming and page modes; `ResponseSession` server-side partial saves with resume tokens, consent, retention purge and a completion funnel endpoint/card.
- **Integration console (#15):** masked secrets, secret rotation, delivery timeline, signed headers with event IDs, exponential backoff with jitter, replay and test endpoints; see [docs/webhooks.md](docs/webhooks.md).
- **Response explorer and cross-tabs (#16):** server-side paginated responses, shared filter contract, saved report views, cross-tab with suppression threshold, CSV export.
- **Metric dashboards (#17):** explicit `validation_rules.metric` (nps/csat/ces), analytics metric/trend/segment fields, metrics CSV export and a dashboard page.
- **Goal generation diagnostics (#18):** validated brief, proposal diagnostics, editable review with alternatives, cooperative cancel.
- **Review comments and activity (#14):** question comment threads, draft review status, activity timeline.
- **Release gates (#20, offline parts):** accessibility check (`scripts/accessibility-check.cjs`), capacity measurement script (`scripts/capacity-check.py`), CI accessibility job and [docs/release-gates.md](docs/release-gates.md). External staging, domain, SMTP and measured capacity remain pending.

Remaining open issues: #12 (distribution workspace/campaigns) and #19 (file uploads) are not implemented in this delivery.
