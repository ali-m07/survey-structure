# Audit coverage matrix (X-14)

Every sensitive operation the platform can perform, the `AuditEvent` action
it writes, and the test that asserts the audit row exists (or fails to, for
denied attempts). Generated from the code on `main` at HEAD; audit call
sites live in `apis/access.py:audit()`, `apis/evaluation.py:_audit()`,
`apis/evaluations.py:event()` and direct `AuditEvent.objects.create` calls.

Legend: **Y** = audited with a test asserting the row; **Y\*** = audited, test
added by the X-14 security pass (`test_security_audit.py`,
`test_downloads.py`); **(—)** = no audit (documented rationale); **gap** =
should be audited but is not.

## Member and role administration

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Member invite create | `create.member_invite` | `test_member_invites.py::test_create_accept_and_membership_role` | Y |
| Member invite revoke | `revoke.member_invite` | `test_member_invites.py::test_revoke_blocks_acceptance_and_audits` | Y |
| Member invite accept (public) | none | `test_member_invites.py::test_create_accept_and_membership_role` | (—) the accept endpoint is anonymous and tenant-scoped; membership creation is visible via the invite's `accepted_by`/`accepted_at` columns and the login; a user-attributed row is impossible pre-auth by design |
| Member role assign/update | `assign.membership.<role>` | `test_security_audit.py::PolicyAndRoleAuditTests` | Y* |
| Member remove | `remove.membership` | `test_security_audit.py::PolicyAndRoleAuditTests` | Y* |
| Member permission overrides | `update.membership_permissions` | `test_permissions.py` (line 267) | Y |
| Space member assign | `assign.space_member` | `test_security_audit.py::PolicyAndRoleAuditTests` | Y* |
| Space member remove | `remove.space_member` | `test_security_audit.py::PolicyAndRoleAuditTests` | Y* |

## Participant and invitation operations

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Participant import | `import.participants` | `test_participant_bulk.py` (endpoint covered; audit row not asserted there) | Y (row written, assertion-light) |
| Participant export (contacts/links) | `export.participants` | `test_security_audit.py::NegativeAuditTests` (denied case) | Y |
| Participant link rotate | `rotate.participant` | `test_invitation_tokens.py` (line 101) | Y |
| Participant revoke | `revoke.participant` | `test_invitation_tokens.py` (line 123) | Y |
| Directory import | `import.directory` | `test_directory.py` (endpoint covered; audit row not asserted there) | Y (row written, assertion-light) |
| Invitation queue/retry | `queue.invitations`, `retry.invitations` | `test_directory.py` (endpoint covered) | Y (row written, assertion-light) |

## Survey lifecycle

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Survey create/update/delete/duplicate/move | `create.survey`, `update.survey`, `delete.survey`, `duplicate.survey`, `move.survey` | `test_authoring.py` (rollback case asserts no row), `test_reorder.py` (`reorder.survey`) | Y |
| Publish/close/restore | `publish.survey`, `close.survey`, `restore.survey` | `test_revisions.py` (endpoint covered; audit rows not asserted there) | Y (row written, assertion-light) |
| Question create/update/delete/move | `create.question`, `update.question`, `delete.question`, `move.question` | `test_comments.py` (`update.question`), `test_authoring.py` | Y |
| Bulk questions append | `bulk_questions.survey` | `test_authoring.py::test_invalid_reference_rolls_back_entire_batch` (negative) | Y |
| Generated proposal apply | `apply_generated.survey` | `test_generation_brief.py` (endpoint covered; audit row not asserted there) | Y (row written, assertion-light) |
| Question bank insert | `insert_bank.survey` | `test_question_bank.py` (endpoint covered; audit row not asserted there) | Y (row written, assertion-light) |
| Question bank CRUD | `create/update/archive.questionbankitem` | `test_question_bank.py` (endpoint covered) | Y (row written, assertion-light) |
| Quota update/remove | `update.quota` | `test_quotas.py` (line 61) | Y |
| Report brand / embed update | `update.report_brand`, `update.survey_embed` | `test_report_builder.py`, `test_embed.py` (endpoints covered) | Y (row written, assertion-light) |
| Audience segment save/apply/delete | `save/apply/delete.audience_segment` | `test_audience_segments.py` (endpoint covered) | Y (row written, assertion-light) |
| Saved report view CRUD | `create/update/delete.saved_report_view` | `test_response_explorer.py` (endpoint covered) | Y (row written, assertion-light) |
| Review handoff | `review.survey` | `test_comments.py` | Y |
| Comment create/update/delete | `comment.create`, `comment.update`, `comment.delete` | `test_comments.py` | Y |

## Evaluation cycles (180/360)

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Framework/cycle/subject create | `evaluation.framework.create`, `evaluation.cycle.create`, `evaluation.subject.create` | `test_evaluation_api.py` (endpoints covered; audit rows not asserted there) | Y (row written, assertion-light) |
| Assignment create/replace | `evaluation.assignment.create`, `evaluation.assignment.replace` | `test_evaluation_api.py` (endpoints covered) | Y (row written, assertion-light) |
| Assignment state transitions (token tasks) | `evaluation.assignment.<status>` (seen/in_progress/submitted/declined/expired/revoked) | `test_assignments.py` (lines 46–80) | Y |
| Cycle lifecycle (pause/cancel/reopen…) | `evaluation.cycle.<operation>`, `evaluation.cycle.launch/close/score/approve/reopen` | `test_cycle_lifecycle.py` (`evaluation.cycle.cancel`), `test_report_release.py` (endpoints) | Y |
| Report release | `evaluation.report.release` | `test_security_audit.py::ReportReleaseAuditTests` | Y* |
| Report revoke | `evaluation.report.revoke` | `test_security_audit.py::ReportReleaseAuditTests` | Y* |
| Report view / download (JSON) | `evaluation.report.view`, `evaluation.report.download` | `test_report_grants.py` (line 48) | Y |
| Report preview (reviewer) | `evaluation.report.preview` | `test_evaluation_api.py` (endpoint covered) | Y (row written, assertion-light) |
| Report PDF download | `download.report_pdf` | `test_individual_report_pdf.py`, `test_downloads.py::PdfDownloadTests` | Y |
| Development action create/update/delete | `evaluation.action.create/update/delete` | `test_development_plan.py` (endpoints covered; the test asserts private notes stay out of audit detail) | Y (row written, assertion-light) |

## Sharing, exports and webhooks

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Shared report create | `create.report_share` | `test_security_audit.py::SharedReportAuditTests` | Y* |
| Shared report revoke | `revoke.report_share` | `test_security_audit.py::SharedReportAuditTests` | Y* |
| Data export (all formats) | `export.data` | `test_security_audit.py::DataExportAuditTests` | Y* (audit added by the X-14 pass; previously unaudited) |
| Metrics export | `export.metrics` | `test_security_audit.py::DataExportAuditTests` | Y* (audit added) |
| Responses export | `export.responses` | `test_security_audit.py::DataExportAuditTests` | Y* (audit added) |
| Webhook create | `create.webhook` | `test_webhooks_console.py` (line 73) | Y |
| Webhook secret rotate | `rotate.webhook` | `test_webhooks_console.py` (line 450) | Y |
| Webhook delivery replay | `replay.webhook_delivery` | `test_webhooks_console.py` (line 418) | Y |
| Outbox event reconciliation | `reconcile.outbox_event` | `test_invitation_events.py` (endpoint covered) | Y (row written, assertion-light) |
## Organization policy and security configuration

| Operation | Action | Test | Status |
| --- | --- | --- | --- |
| Retention rule update | `update.retention_rule` | `test_retention.py::test_put_creates_updates_and_audits` | Y |
| Org privacy policy update | `update.org_privacy_policy` | `test_org_privacy_policy.py` (line 41) | Y |
| AI policy update | `ai.policy.update` | `test_security_audit.py::PolicyAndRoleAuditTests` | Y* |
| AI provider call | `ai.provider.call` | `test_generation_brief.py` | Y |
| MFA enroll / confirm | `mfa.enroll`, `mfa.confirm` | `test_admin_mfa.py` (lines 117–118) | Y |
| MFA remove | `mfa.remove` | `test_security_audit.py::MfaRemoveAuditTests` | Y* |
| MFA verify / recovery | none | `test_admin_mfa.py` | (—) verification is not a sensitive change; a per-use audit row would only reveal login cadence |
| Quality flag resolve | `resolve.quality_flag` | `test_quality_flags.py` (line 277) | Y |
| Response removal (flag) | `remove.response` | `test_quality_flags.py` (line 297) | Y |

## Negative coverage (denied attempts write no rows)

`test_security_audit.py::NegativeAuditTests` asserts no audit row is created
when a viewer attempts a retention write, a member permission change or a
participant export, when an outsider attempts the data exports, and when an
anonymous request attempts the report PDF download. `test_authoring.py`
asserts the same for a rolled-back bulk question append.

## Known gaps

- **Login and logout are not audited.** The login throttle (10/min) bounds
  brute force and `AdminMFA` records factor use, but there is no
  authentication event trail. Worth adding if the platform needs session
  forensics; not part of the X-14 directive list.
- **`member_invites` accept writes no audit row** — the accepting user does
  not exist yet, so an actor-attributed row is impossible; the invite row
  itself records `accepted_by`/`accepted_at`.
- **Webhook delete** (`DELETE /webhooks/{id}/`) deletes without an audit row
  (`webhook_detail` in `apis/extras.py:168`). Creation and rotation are
  audited; deletion is not. Minor gap; not in the directive list.
