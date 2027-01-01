# Threat model (working draft)

Scope: the Porsnama survey platform as it exists in this repository (Django REST API, Next.js frontend, PostgreSQL, background jobs, local Docker Compose). External staging, domain, HTTPS termination and SMTP provider are not yet configured and are marked **blocked** where relevant.

## Assets

1. Response content and participant identity (emails, invitation tokens, IP addresses, answer values).
2. Organization isolation boundary (`tenant_id` data).
3. Invitation tokens / personal links and resume tokens.
4. Webhook secrets and signed payloads.
5. Administrator credentials and sessions.
6. Audit history.
7. Files produced by exports (CSV/XLSX/PDF).

## Trust boundaries

- Browser ↔ API: token authentication (`Token`), `X-Tenant-ID` header selects the organization membership; all authorization decisions are server-side.
- API ↔ database: single service account, tenant scoping in queries (`apis/access.py`).
- API ↔ outbound webhooks: signed HTTP POST with SSRF validation.
- API ↔ email/directory providers: optional SMTP/AD/Entra/Graph, configured server-side only.
- Background jobs (`run_survey_jobs`, `send_reminders`, `purge_response_sessions`) share the same process and permissions.

## Threats and current mitigations

| # | Threat | Mitigation in repo | Status |
| --- | --- | --- | --- |
| T-01 | Cross-tenant data access by swapping ids or `X-Tenant-ID` | `organization_member` resolves membership for the requested tenant; `allowed_surveys`/`allowed_spaces` scope every queryset; tests assert 404 across tenants | confirmed (tests) |
| T-02 | Role escalation (viewer writing, space viewer editing) | `organization_member(write=True)` rejects viewer; `_space_scope` caps space role by org role; `space_members` protects admins and self | confirmed (tests) |
| T-03 | Org admin / editor sees responses they should not | Currently admin/editor can view raw responses and identity; A1 permission overrides separate `view_responses`, `view_identity`, `view_analytics`, `export`, `view_invitations` | partial (A1 slice) |
| T-04 | Stale editor silently overwrites concurrent edits | `If-Match`/`expected_revision` 409 conflict, revision bump on structural mutations, builder conflict panel | confirmed (tests) |
| T-05 | Published structure mutated after responses | `editable()` rejects edits outside draft; publishing snapshots `SurveyRevision`; restore creates a new draft | confirmed (tests) |
| T-06 | XSS through authored HTML | Server bleach allowlist (`services/rich_content.py`), client DOMPurify + style allowlist (`QuestionContent.tsx`), tests for script/handler/javascript rejection | confirmed (tests) |
| T-07 | CSV/formula injection in exports | CSV BOM, formula prefix guard in export/participants/explorer, openpyxl string cells | confirmed (tests) |
| T-08 | SSRF via webhook URLs | `validate_url` requires HTTPS (loopback only in DEBUG or allowlist), rejects private/loopback/link-local resolutions, re-validated at delivery | confirmed (tests) |
| T-09 | Webhook secret leakage | Secrets masked in list/detail (`masked_secret`), returned once on create/rotate, redacted from delivery errors; signature headers documented | confirmed (tests) |
| T-10 | Duplicate submission / replay | `(survey, response_id)` unique, idempotent submit, atomic session finalization, delivery `event_id` dedupe guidance | confirmed (tests) |
| T-11 | Invitation token exposure | Tokens stored raw in `Participant.token`, exported only via write-scoped export; planned hashing with migration preserving active links | partial |
| T-12 | Anonymous response linked to identity | `Participant.is_anonymous` hides participant/ip in submission serializer; anonymous real mode without linkage is planned for evaluation cycles | partial |
| T-13 | Privilege changes without trace | `AuditEvent` on member/space/webhook/review/comment/revision actions; activity endpoint sanitizes detail; full matrix in `docs/audit-coverage.md` | confirmed (tests) |
| T-14 | Brute-force login / submission spam | DRF throttles `login 10/min`, `submission 30/min`, `generation 5/min` | confirmed (config) |
| T-14a | Stolen/weak administrator password grants full access | TOTP second factor (`AdminMFA`): login with a confirmed factor returns `401 mfa_required` until a valid `mfa_code` or unused `mfa_recovery` is supplied; secrets are per-user, 8 single-use recovery codes are stored as SHA-256 hashes; replay of an accepted TOTP step is rejected via the `last_used_at` step marker. Limitation: TOTP secrets are stored plaintext in the database (at-rest encryption is an external key-management prerequisite). `MFA_REQUIRED_FOR_ADMINS` (default true when `DEBUG=False`) blocks member-admin endpoints for admins without a confirmed factor | confirmed (tests; `test_admin_mfa.py`) |
| T-15 | Secrets in repository/logs | `.env*` local files excluded; settings read env; webhook errors redacted; reports must not include raw tokens/passwords | partial (process) |
| T-16 | Missing HTTPS / secure cookies in deployment | `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` when `DEBUG=False`; Caddy/Traefik configs prepared | blocked (no staging target) |
| T-17 | File upload abuse | File questions deliberately unsupported; issue #19 planned with storage, size/type validation and signed downloads. Every creation path rejects `file_upload`/`voice` with a 400 (`QuestionSerializer`, question-bank validator, `validate_proposal`, template/revision restore guards) — verified by `test_security_audit.py::FileQuestionRejectionTests` (2027-01-01) | confirmed for the rejection surface (feature itself: missing, issue #19) |
| T-18 | AI prompt injection from response text | Generation is authoring-only; response text analysis is keyword frequency; external AI optional and disabled by default | partial |

## Privacy and retention

- Partial response sessions: consent text per survey, `expiration_days` for resume token, `retention_hours` before purge, `purge_response_sessions` command; finalized submissions clear partial answers.
- Organization retention rules (X-14): one `RetentionRule` per tenant (`GET/PUT /api/v1/survey/retention/`, write needs `manage_members`, audited as `update.retention_rule`). `purge_expired` runs in the jobs loop each cycle and deletes `response_sessions` (by `updated_at`), `submissions` (by `submitted_at`; answers cascade) and `audit_events` (by `created_at`) older than the cut-off, and anonymizes answer bodies (`answer_text=''`, `answer_value={}`) when `answers` is listed without `submissions`. `DeliveryEvent` rows are not tenant-scoped; only rows whose `detail` JSON carries the rule's `tenant_id` are purged — rows without it are kept, verified by `test_security_audit.py::RetentionDeliveryEventTests`. Participant identity is never deleted by these rules (identity erasure is a separate process). Confirmed by `test_retention.py`.
- Exports are generated synchronously and returned with `Cache-Control: private, no-store` (participant links/contacts, data/metrics/responses exports, evaluation PDFs and JSON reports); file permissions must be re-checked before any future queued export download. Data exports (`export.data`, `export.metrics`, `export.responses`) write an `AuditEvent` row per download (added in the X-14 pass; asserted by `test_security_audit.py::DataExportAuditTests`).
- Suppression threshold (default 5) is a product policy, not an anonymity guarantee; it is applied to cross-tab cells and metric segments.
- Encrypted backups (X-14): `manage.py encrypt_backup` seals dumps with a key derived from the `BACKUP_ENCRYPTION_KEY` environment secret. With the `cryptography` package (in requirements) it uses AES-256-GCM with PBKDF2-HMAC-SHA256 derivation, a random salt and nonce per file; the legacy `shake_256` keystream fallback remains only as an explicit refusal path behind `--allow-weak` and must never be used for real backups. Roundtrip covered by `test_backup_encryption.py`; drill documented in `docs/release-gates.md`.

## Open risks to track in the backlog

1. Raw invitation tokens are hashed at rest since migration 0039; legacy rows keep raw tokens until rotated.
2. Fine-grained response/identity/export permissions for existing roles (delivered in the A1 permission slice).
3. No database-level RLS; isolation relies on application queries and tests.
4. No rate limiting on public partial-session endpoints beyond the submission throttle (verify).
5. Webhook DNS rebinding between validation and delivery (re-validation at delivery mitigates; pinning/resolution cache is a future hardening).
6. Real SMTP/OIDC/SAML/SCIM flows are not implemented yet (blocked on providers). Admin MFA (TOTP) is now implemented (`AdminMFA`, `services/mfa.py`); provider-based MFA remains blocked.
7. TOTP secrets are sealed at rest with AES-256-GCM (see the note below); without `MFA_SECRET_KEY` sealing is inactive and secrets remain plaintext — the key remains an external deployment prerequisite.
8. Certified backup encryption is delivered (AES-256-GCM via the `cryptography` package); the weak `shake_256` fallback remains only behind `--allow-weak` and must never be used for real backups.
9. The login `mfa_required` 401 does not distinguish a missing code from a wrong one (by design); the login throttle (10/min) bounds brute-forcing the 6-digit code space only weakly — a stronger per-account lockout is future hardening.
10. Shared report links (X-6) look up `token_digest` with a plain equality query (`apis/report_share.py`): the token is 256-bit `secrets.token_urlsafe(32)` and only its SHA-256 digest is stored, so enumeration is infeasible, but the lookup is not constant-time — a timing side channel could in principle distinguish "digest exists" from "digest missing". The `AllowAny` endpoint has no throttle beyond the DRF defaults. Informational only; exploitation requires sub-millisecond network timing on a shared-link oracle.
11. The process-local published-structure cache (`services/validation.py`, X-16 work) is active during the test suite — Django's runner forces `settings.DEBUG=False`, defeating the cache's own `_cache_enabled()` test-isolation guard — and it survives `TestCase` transaction rollbacks, serving stale `Question` rows keyed by `(survey pk, published_revision)`, which repeat across tests. Evidence (2027-01-01, full `app.surveys` suite, 530 tests): 15 failures in `test_response_explorer`, `test_quality_flags`, `test_option_identity`, `test_translation_publish` — every failing test passes alone; the same suite run with `--debug-mode` (cache disabled) drops to 1 failure, and that one is a DEBUG-sensitivity artifact of `tests.py::test_webhook_queue_and_mock_delivery` (the SSRF guard intentionally allows loopback webhook URLs when `DEBUG=True`). Owner: the Performance agent (their file). Fix direction: clear the cache in `setUp`/`tearDown`, or key it per-database, or disable it under an explicit test flag rather than `not DEBUG`.

- TOTP secrets are sealed at rest with AES-256-GCM under a key derived from the MFA_SECRET_KEY environment secret (outside the database and Git); plaintext legacy rows remain readable and are re-sealed on the next write. Without MFA_SECRET_KEY, sealing is inactive and verification still works (documented limitation).
- Backups use AES-256-GCM (cryptography package in requirements) with PBKDF2-HMAC-SHA256 key derivation; the weak shake_256 fallback remains only as a refusal path behind --allow-weak.
