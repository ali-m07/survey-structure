# QA verification pass — 2027-01-01

Independent QA verification of the `confirmed` backlog rows with executable
evidence, plus boundary/concurrency spot-audits of the risky paths (role
changes, transfers, exports, revocation, concurrent operations, retry,
anonymous data, direct API access). Product code was not modified; the only
files added by this pass are the two test modules and this document (plus one
proven-flaky test fix in `test_admin_mfa.py`, §3 D-QA-2) and the
`pending audit` → verified updates in `docs/backlog.md`'s story map.

Working tree at verification time: `main` at `89d58f3` (the security agent's
commit `fix(security): close stored-template type bypass, export audits and
download headers` landed mid-pass; the directive's stated HEAD `c3a4f37` was
two commits earlier) plus the X-15 profiling agent's uncommitted changes to
`apis/public.py`/`services/validation.py` and this pass's files. All final
results below are against that combined state; the story map in
`docs/backlog.md` now carries `verified 2027-01-01 (QA pass)` per row.

## 1. Commands run and results (final re-verification at HEAD 89d58f3)

| Check | Command | Result |
| --- | --- | --- |
| Backend suite (definitive, including new QA files) | `python scripts/run-tests.py --suite backend` | PASS — `backend-check` 0 issues, `backend-migrations` no changes, **530 tests OK, skipped=3**. Baseline before new files: 462 tests OK, skipped=2. The +68 are this pass's 31 new tests plus the security agent's `test_downloads.py`/`test_security_audit.py`. |
| New: boundary spot-audits | `manage.py test app.surveys.test_qa_boundaries` | PASS — **27/27 tests** |
| New: concurrency/retry spot-audits | `manage.py test app.surveys.test_qa_concurrency` | PASS — **3/3 sequential tests; 1 PostgreSQL-guarded test skipped** (§4) |
| Frontend unit tests | `cd frontend && npm run test:unit` | PASS — logic (4 shared scenarios + route trace), richText, csvImport, theme, proposalDiagnostics |
| TypeScript | `cd frontend && npx --no-install tsc --noEmit` | PASS — exit 0, no errors |
| Locales | `python scripts/check-locales.py` | PASS — 1726 messages verified across en, fa, fr |
| Browser regression (authoring) | `E2E_BASE_URL=http://localhost:3000 E2E_CHANNEL=chrome E2E_USERNAME=survey-admin node tests/authoring.cjs` against the running Docker stack (no rebuild) | PASS — `Passed fa-390, fa-1440, en-390, en-1440, fr-390, fr-1440` (3 languages × 2 viewports), exit 0, temporary draft removed. No request 500s; the API image was not rebuilt mid-run. Note: `logs/browser/failure.txt` is a stale artifact from 2026-12-30 (port 3022), not from this run. |

## 2. Verified story → evidence

Evidence is the test file/test name (all green in the runs above) or the
command from §1. "New" rows are the tests added by this pass
(`test_qa_boundaries.py`, `test_qa_concurrency.py`).

| Story | Status claim | Evidence |
| --- | --- | --- |
| A1-1 explicit permissions | confirmed | `test_permissions.py` (defaults, overrides, space narrowing); new `MemberPermissionBoundaryTests`, `ResponseAndExportBoundaryTests.test_revoked_overrides_actually_revoke_their_endpoints` |
| A1-2 admin without response access | confirmed | `test_permissions.py::test_admin_without_view_responses_override_is_denied`; new `DirectUrlAccessTests` |
| A1-4 org member invites | confirmed | `test_member_invites.py` (single-use, expiry, revoke, no account disclosure); new `MemberInviteBoundaryTests` (viewer 403, cross-tenant revoke 404, empty foreign listing) |
| A1-5 permission editor UI | confirmed | browser `tests/authoring.cjs` (team page/permission editor exercised end to end) |
| A2-1 short path + Likert | confirmed | browser `tests/authoring.cjs` (all 12 question types created, previewed, saved); `test_authoring.py` |
| A2-2 translation status/publish check | confirmed | `test_translation_publish.py`, `test_translations.py` |
| A2-3 dual-language display | confirmed | `test_translations.py::test_dual_display_does_not_duplicate_a_question_or_change_its_answer_key`; `frontend/tests/logic.cjs` (unit) |
| A2-4 draft from published + diff | confirmed | `test_revisions.py` (restore/draft remap, diff baseline, immutability) |
| A3-1 CSV preview then confirm | confirmed | `test_participant_bulk.py::test_preview_is_read_only_and_matches_commit` |
| A3-2 import/generate/send separate; no duplicate imports | confirmed | `test_participant_bulk.py::test_import_4000_unique_links_and_reimport` (4000 rows, re-import → `created=0`, `existing=4000`); `test_campaigns.py` |
| A3-3 hashed links, rotation revokes old | confirmed | `test_invitation_tokens.py`; new `RotationRetryTests` (old token 400, new token 201, one submission) |
| A3-4 tracking states + 4000 fixture | confirmed | `test_tracking_states.py::test_4000_row_fixture` (exclusive states reconcile); `test_invitation_events.py` (scanner does not consume) |
| A3-5 anonymous mode | confirmed | `test_anonymous_distribution.py`; new `AnonymousSurfaceTests` (public payload, submissions listing, both response exports, participant export, tracking and history never expose identity/IP/token; legacy anonymous-participant row neutralized by `SubmissionSerializer`) |
| B-1 logic tree | confirmed | `test_logic.py`; `frontend/tests/logic.cjs` |
| B-2 randomization | confirmed | `test_display_order.py`; `frontend/tests/displayOrder.cjs` |
| B-3/B-4 revisions + snapshots | confirmed | `test_revisions.py` (optimistic writes, revision binding, incompatible links) |
| B-5 quotas, last slot | confirmed | `test_quotas.py::test_last_slot_two_distinct_submissions_yield_one_success`, `test_same_response_id_retry_is_idempotent_and_does_not_double_count`; sequential re-verified by new `SubmitIdempotencyTests` |
| B-6 outbox | confirmed | `test_delivery_outbox.py::test_enqueue_dedupes_and_reuses_rows` (same dedupe key → one row) |
| C-1 directory import idempotent | confirmed | `test_org_directory.py::test_preview_and_repeatable_apply` (re-apply → `changed=0`, tenant isolation) |
| C-2 relationships/conflicts | confirmed | `test_directory_relationships.py`, `test_evaluation_api.py` (duplicate pair 409, self-only-for-self 400) |
| C-3 cycle state machine | confirmed | `test_cycle_lifecycle.py`, `test_evaluation_api.py` |
| C-4 assignment states | confirmed | `test_assignments.py` (revoke restricted/terminal, expiry on close) |
| C-5 competency framework | confirmed | `test_evaluation_api.py::test_custom_behaviors`, `test_evaluation_scoring.py` |
| C-6 reference scoring | confirmed | `test_evaluation_scoring.py` (golden 180/360 fixtures, reverse scoring, suppression) |
| C-7 identity modes + org policy | confirmed | `test_evaluation_api.py::test_anonymous_cycle_stores_no_rater_identity`, `test_org_privacy_policy.py`; new `OrgPolicyBoundaryTests` (viewer 403, tenant isolation) |
| C-8 disclosure service | confirmed | `test_disclosure.py` (rules + spy-verified wiring) |
| D-1 individual report | confirmed | `test_evaluation_api.py::test_release_and_reopen`, `test_period_comparison_uses_only_released_history` |
| D-2 Persian PDF | confirmed | `test_individual_report_pdf.py` (story builder + HTTP: 403 unreleased/revoked/outsider, PDF bytes valid, audit) |
| D-3 release/revoke | confirmed | `test_report_grants.py` (audience grants, revocation, membership removal cuts access); new `DirectUrlAccessTests.test_space_membership_removal_cuts_file_access` |
| D-4 development plan | confirmed | `test_development_plan.py` (private notes, coaching revocation) |
| D-5 reopen invalidates release | confirmed | `test_report_release.py::test_reopening_requires_new_score_and_approval` |
| X-1 distribution workspace | confirmed | `test_campaigns.py`, `test_audience_segments.py` |
| X-2 multi-channel delivery | confirmed | `test_delivery_outbox.py` (windows, caps, retry, bounce suppression, HMAC ingestion) |
| X-3 quality flags | confirmed | `test_quality_flags.py`; new `QualityFlagBoundaryTests` (cross-tenant 404, viewer cannot remove responses) |
| X-5 org analytics | confirmed | `test_analytics_comparison.py`, `test_metrics.py` |
| X-6 report builder/sharing | confirmed | `test_report_builder.py`, `test_report_share.py`; new `SharedReportBoundaryTests` |
| X-7 AI insights | confirmed | `test_ai_insights.py` (policy gate, injection-safe payloads, honest unavailable) |
| X-8 templates | confirmed | `test_question_bank.py::test_employee_templates_save_insert_and_branch_on_local_ratings` |

Cross-tenant and permission boundary sweep (new, all green):
`/members/{id}/permissions/`, `/members/invites/` (+ revoke), participant
rotate/revoke, `retention/`, `evaluation/org-policy/`, `surveys/{id}/quota/`,
quality-flag listing + resolve, `surveys/{id}/responses/` (+ detail +
export), `export/`, `metrics/export/`, `participants/export/`,
`report-shares/` (+ public `shared-report/`), question bank writes — each
asserted for cross-tenant 404 and viewer/revoked-override 403 in
`test_qa_boundaries.py`.

## 3. Defects found

**D-QA-1 (suspected, not reproduced in this pass) — concurrent duplicate
submit may 500 on PostgreSQL instead of returning the winner's receipt.**

* Repro (encoded in `test_qa_concurrency.ConcurrentDuplicateSubmitTests`):
  two threads POST the same `response_id` to
  `/api/v1/survey/public/surveys/{id}/submit/` at the same instant.
* Expected: one 201, the loser returns 200 with the winner's receipt id, one
  `Submission` row (via the `previous` fast path or the `IntegrityError`
  fallback in `apis/public.py` submit, the `except IntegrityError` block).
* Actual (static analysis; the race was not executed against PostgreSQL in
  this pass): for a parentless model like `Submission`, Django's
  `Model.save_base` wraps the insert in `mark_for_rollback_on_error`, not a
  savepoint (django/db/models/base.py:870-873). On PostgreSQL the failed
  INSERT aborts the surrounding `@transaction.atomic` transaction, so the
  fallback's re-query inside the `except IntegrityError` block should raise
  `InternalError` (InFailedSqlTransaction) → 500 for the losing request, not
  the idempotent 200 the comment promises.
* Why not executed: the guarded test skips on SQLite (the default test
  backend), and running a PostgreSQL test database was deliberately avoided
  while the Performance agent measures capacity against the shared Docker
  PostgreSQL stack. The test is ready; it needs a dedicated PostgreSQL run
  (e.g. `python scripts/run-tests.py --suite backend --postgres` when no
  capacity measurement is in flight).
* Suspected file: `apis/public.py` (owned by the X-15 agent — reported, not
  fixed). Sequential retries are unaffected and verified idempotent.

**D-QA-2 (reproduced and fixed as a test defect) — time-dependent MFA replay
assertion in `test_admin_mfa.py`.**

* Repro: run `LoginMfaFlowTests::test_confirmed_mfa_requires_code_and_issues_token_with_valid_code`
  so that the 30-second TOTP step boundary crosses between the two logins.
  It failed in one of this pass's full-suite runs (`200 != 401`).
* Cause: the test called `_code_for(self.mfa, 1)` twice — after the first
  successful login the marker sits at step S+1; if the wall clock crosses
  into step S+1 mid-test, the recomputed call yields the code for step S+2,
  a genuinely new code that legitimately logs in (verified with the service
  directly: recomputed code accepted after the boundary, same literal code
  refused). The code under test is correct; the assertion was time-dependent.
* Fix (test-only, in scope): compute the code once and replay the same
  literal string, which is the actual replay scenario.
  File: `services/3-survey_engine_service/app/surveys/test_admin_mfa.py`.

**D-QA-3 (resolved, attributed to concurrent tree edits — reported for the
lead's awareness, no action needed) — transient full-suite failures.**

* Repro: two full-suite runs executed while other agents were editing the
  tree failed with 15/14 failures concentrated in
  `test_option_identity.py`, `test_quality_flags.py`,
  `test_response_explorer.py`, `test_translation_publish.py` (choice
  id/option validation mismatches) and once in `test_admin_mfa.py`.
* Expected: suites green at the tree's final state.
* Actual: against the final tree the identical modules pass in isolation,
  in the alphabetical prefix (252 tests OK), in the alphabetical suffix (260
  tests OK) and in the definitive full run (530 tests OK). The mid-run
  failures coincide with `apis/public.py` (03:21) and `services/validation.py`
  (03:39) being modified by the X-15 agent while the suite was executing:
  Django imports each module once, so a run that started before an edit uses
  a mix of old and new code. No product defect exists at the final state.

No other reproducible defects: every baseline suite, the browser regression
and all 30 new tests passed. No stale-test assertions were found — the raw
`participant.token` references in existing tests are deliberate legacy-row
fixtures, which the digest contract explicitly still supports ("historical
rows keep tokens until rotated", `services/invite_codes.py`).

## 4. Skips and warnings audit

Full-suite skips (3, all in the acceptable categories named in the QA
directive):

| Skip | Reason | Judgement |
| --- | --- | --- |
| `test_authoring.ConcurrentAuthoringTests.test_delete_waits_for_append_before_collecting_children` | `Requires PostgreSQL row locks` | Acceptable — the directive explicitly allows the PostgreSQL-only concurrency skip; SQLite cannot represent interleaved transactions. |
| `test_backup_encryption.EncryptBackupTests.test_command_requires_allow_weak_without_cryptography` | `cryptography is installed; the weak gate is not reachable` | Acceptable — explicitly allowed; the weak-fallback gate it tests is unreachable in this environment by design. |
| `test_qa_concurrency.ConcurrentDuplicateSubmitTests.test_concurrent_same_response_id_creates_exactly_one_submission` (new) | `Requires PostgreSQL row contention` | Acceptable — same category as the first skip; mirrors the existing convention. Not run against PostgreSQL in this pass (see D-QA-1). |

Warnings: the suite emits several `RuntimeWarning: DateTimeField
AdminMFA.last_used_at received a naive datetime` lines. This is a documented,
deliberate design choice (`services/mfa.py::step_start` stores naive-UTC so
the value round-trips exactly on SQLite; see the comment there), not a
defect. No deprecation warnings from Django/DRF were emitted, and
`manage.py makemigrations --check --dry-run` reports no pending migrations.

## 5. Not run (manual or out of scope)

* **Real screen-reader / assistive technology passes** — not run. The
  automated accessibility suite (`scripts/run-tests.py --suite accessibility`)
  was not part of this pass either.
* **Anything on staging** (X-16: HTTPS, domain, real mail/webhooks) — not
  run; no staging target exists.
* **Capacity/load measurement** — not run; owned by the Performance agent
  and explicitly excluded to avoid concurrent load.
* **PostgreSQL-only concurrency tests** (the existing authoring race and the
  new duplicate-submit race) — skipped on SQLite, not executed against
  PostgreSQL in this pass to avoid creating a test database on the shared
  Docker PostgreSQL during the capacity measurement (see D-QA-1).
* **Other browser suites** (`tests/evaluations.cjs`, `tests/explorer.cjs`) —
  not run; the directive scoped the browser re-run to `tests/authoring.cjs`.
* **Image rebuild** — not performed (Performance agent owns the API image;
  web image was current).

## 6. Backlog impact

The 36 `pending audit` rows in `docs/backlog.md`'s story verification map
were updated to `verified 2027-01-01 (QA pass)` with per-row evidence
pointers; rows that could not be verified by execution (the `planned`/`missing`
stories) keep their `not started` status. No `confirmed` row failed its
evidence, so no slice-table status was changed. The single suspected product
defect (D-QA-1) concerns the X-15 note about the `IntegrityError` fallback,
and X-15 is already `partial`; the finding is recorded here for the lead. The
new tests (`test_qa_boundaries.py`, `test_qa_concurrency.py`) are permanent
regression coverage for the boundary and retry contracts.
