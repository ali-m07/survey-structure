# Roadmap status

This file tracks the GitHub roadmap issues (#1–#21) and the contracts delivered against the existing Porsnama platform. It does not replace the issue threads on GitHub. Delivery status is reported against the acceptance criteria; unimplemented items are listed explicitly.

## Execution waves

### Wave 1 — Reliable contracts and logic

| Issue | Status | Delivered in this delivery |
| --- | --- | --- |
| #1 Cover rich authoring and concurrent writes with regression tests | Closed earlier | Existing regression coverage (see git history) |
| #2 Introduce a question capability registry and complete choice controls | Mostly complete | `Answer.selected_option_ids` keeps stable option UUIDs; analytics counts by id across renames; exports add `[codes]` columns when ids exist. Existing capability registry and builder controls retained. |
| #3 Build compound conditions and a survey flow inspector | Closed earlier | Existing logic engine and flow inspector |
| #4 Add explicit survey revisions and optimistic write protection | Delivered | `Survey.revision`/`published_revision`, `SurveyRevision` snapshots on publish, `If-Match`/`expected_revision` 409 `revision_conflict`, `GET surveys/{id}/revisions/`, `POST surveys/{id}/revisions/{n}/restore/`, builder conflict panel and history panel |

### Wave 2 — Efficient authoring

| Issue | Status | Delivered |
| --- | --- | --- |
| #5 Drag ordering, undo/redo and efficient navigation | Delivered | `POST surveys/{id}/reorder/` atomic transaction; outline drag/drop, Alt+Arrow moves, bounded undo/redo, search count/highlight, status line |
| #6 Visual rich-text and HTML source modes | Delivered | `RichQuestionEditor` (Visual/HTML tabs, toolbar, piping picker, preview, stripped-markup feedback); `QuestionContent` allowlist synced |
| #7 CSV import mapping and editable bulk review | Delivered | `lib/csvImport.ts` RFC-4180 parser/mapping/builder; 3-step wizard in `BulkQuestionImporter`; page-grouped atomic apply with retry |
| #8 Organization question bank and curated template gallery | Delivered | `QuestionBankItem` + favorites, `/question-bank/` CRUD, `insert-bank/` with reference remapping, `/templates/gallery/` with 4 fa/en/fr starter sets, gallery page and builder panel |

### Wave 3 — Localized respondent experience

| Issue | Status | Delivered |
| --- | --- | --- |
| #9 Localize authored survey content | Delivered | `settings.required_languages` publish check (400 with missing list), per-locale completeness and publish check in the translation workspace, localized export via `?locale=` |
| #10 Theme studio and configurable respondent pages | Delivered | Validated `settings.theme`, `ThemeStudio` panel, CSS-variable theming in `SurveyRunner`, standard/one_question/compact modes, welcome/completion text, contrast warnings |
| #11 Partial responses and completion funnel | Delivered | `ResponseSession` model and public session endpoints (create/get/save/delete with `X-Resume-Token`), submit finalization, retention purge command, `funnel/` endpoint and report card, runner save status and resume link |

### Wave 4 — Access, collaboration and distribution

| Issue | Status | Delivered |
| --- | --- | --- |
| #12 Contact segments, embed distribution, invitation campaigns | Not implemented | — |
| #13 Expand IAM with organization invites, scoped access, account recovery | Not implemented in this delivery | Existing organization/space memberships and directory import remain |
| #14 Review comments, conflict resolution, team activity | Delivered | `SurveyComment` threads, resolve/reopen, `activity/` timeline, `review/` status (does not bump revision), viewer-comment policy `settings.allow_viewer_comments` |
| #15 Integration delivery console and reliable retry scheduling | Delivered | Masked secrets, secret rotation, delivery list/replay/test endpoints, event IDs and signature headers, backoff with jitter, atomic claims, dead-letter status; `docs/webhooks.md` |

### Wave 5 — Analysis and assisted authoring

| Issue | Status | Delivered |
| --- | --- | --- |
| #16 Response explorer with saved filters and cross-tab analysis | Delivered (sync export) | `responses/`, `responses/{id}/`, `cross-tab/`, `responses/export/`, saved `views/`, shared filter contract (`q.<id>__op`, language, dates), explorer UI with detail drawer and cross-tab tab. Queued export with progress is not implemented. |
| #17 Configurable NPS/CSAT/CES dashboards | Delivered | `validation_rules.metric`, `services/metrics.py` formulas, analytics `metric`/`trend`/`metrics`/`segments`, `metrics/export/`, `MetricSetting` and `MetricDashboard` |
| #18 Goal-based generation with editable briefs and diagnostics | Delivered | `validate_brief`, proposal validation against capability registry and logic, `diagnose_proposal` codes, alternatives and cooperative cancel endpoints, editable `ProposalReview` |

### Wave 6 — Attachments and release readiness

| Issue | Status | Delivered |
| --- | --- | --- |
| #19 Secure file questions with real storage and lifecycle controls | Not implemented | — |
| #20 Staging release gates, accessibility and measurable capacity | Offline parts delivered | `scripts/accessibility-check.cjs`, `scripts/capacity-check.py`, CI `accessibility` job, `docs/release-gates.md`. External staging/domain/SMTP and measured capacity remain pending; capacity is **not measured**. |

## Contracts added (summary)

- **Revision token:** header `If-Match: "<revision>"` or JSON `expected_revision`; mismatch returns 409 `{"code":"revision_conflict","detail","expected","current","published_revision"}`.
- **Error shape:** existing DRF validation errors remain; new endpoints use the same shape plus `code` where noted.
- **Filters (explorer/analytics/export):** `start`, `end`, `language`, `participant`, `q.<question_id>=value`, `q.<question_id>__contains|__gte|__lte|__answered|__empty=value`.
- **Settings:** `theme`, `partial_responses`, `required_languages`, `allow_viewer_comments`, `review` (all validated or documented).

## References

- SurveyMonkey public API documentation (conventions only, no code copied): `response_status` values, translation string counts, 409 conflict semantics, pagination and webhook patterns.
- Issue specs: `logs/roadmap-issues/*.md`.
- Webhook verification and retry contract: [docs/webhooks.md](docs/webhooks.md).
- Translation workflow and publish check: [docs/translations.md](docs/translations.md).
- Release gates and accessibility/capacity usage: [docs/release-gates.md](docs/release-gates.md).

## Verification snapshot (local, 2026-12-30)

- `python scripts/run-tests.py --suite backend` — PASS (Django check, no pending migrations, 204 tests, 1 PostgreSQL-only skip).
- `python scripts/run-tests.py --suite frontend` — PASS (production build and TypeScript).
- `python scripts/run-tests.py --suite locales` — PASS (all locale keys/placeholders aligned).
- Frontend unit scripts (`logic`, `richText`, `csvImport`, `theme`, `proposalDiagnostics`, `explorer`) — PASS.
- `scripts/accessibility-check.cjs` — first local run passed DOM checks on 36 page/viewport/motion combinations; two console findings (reduced-motion hydration in `SurveyScene.tsx`, missing favicon) were fixed and need a re-run to confirm green.
- Capacity — not measured; script prepared and documented.
