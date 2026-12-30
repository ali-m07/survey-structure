# Glossary

Working vocabulary for the Porsnama platform. Persian terms in parentheses are the terms used in the product brief.

| Term | Meaning in this repository |
| --- | --- |
| Organization (tenant) | Top-level isolation boundary. Stored as `tenant_id` on `Membership`, `Space`, `Survey`, `QuestionBankItem`, `SavedReportView`, `AuditEvent` and other tenant-scoped rows. A user can belong to several organizations. |
| Membership | A user's account in an organization with a role `admin`, `editor` or `viewer` (`Membership`). |
| Workspace (فضای کاری) | Grouping of surveys inside an organization (`Space`). Access is granted per membership through `SpaceMembership` with role `admin`, `editor` or `viewer`. A survey with `space = null` is personal to its creator. |
| Survey / Form (پرسشنامه / فرم) | A questionnaire (`Survey`) with sections, questions and settings. Currently the form is also the unit of publication; separate `Project`/`Form`/`Campaign` entities are planned. |
| Section (صفحه / بخش) | Ordered page of questions (`Section`). |
| Question (سؤال) | A typed item (`Question`) with `options`, stable `option_ids` (UUIDs), `option_translations`, `translations`, `validation_rules` (logic, metric, settings) and optional sanitized `question_html`. |
| Option | A choice label in `Question.options`; its identity is the UUID at the same index in `Question.option_ids`. Answers store stable ids in `Answer.selected_option_ids`. |
| Revision | Integer counter on `Survey` (`Survey.revision`) bumped on structural changes. `SurveyRevision` stores immutable snapshots; `published_revision` points at the revision snapshotted on publish. |
| Optimistic token | `If-Match: "<revision>"` header or `expected_revision` body field; a mismatch returns HTTP 409 with `code: revision_conflict`. |
| Participant / Invitation | A personalized respondent record (`Participant`) with an opaque `token`, delivery status and timestamps. Import creates participants; sending and linking are separate operations. |
| ResponseSession | Server-side partial response (`ResponseSession`) with opaque `resume_token`, `answers`, `expires_at`, status `partial` / `completed` / `abandoned`. |
| Submission (پاسخ) | A finalized response (`Submission`) with a client `response_id`, optional participant, `revision` (published revision answered) and `Answer` rows. |
| Answer | A single answer (`Answer`) with `answer_value`, readable `answer_text` and `selected_option_ids`. |
| Metric | Explicit semantics attached to a question (`validation_rules.metric`): `nps`, `csat`, `ces`. |
| Suppression threshold | Minimum sample size (default 5) below which cross-tab cells and segments are marked `suppressed` / `insufficient`. A product policy, not an anonymity guarantee. |
| Filter contract | Shared query syntax for analytics, explorer and exports: `start`, `end`, `language`, `participant`, `q.<question_id>=value` with `__contains`, `__gte`, `__lte`, `__answered`, `__empty`. |
| AuditEvent | Append-only record of administrative actions (`action`, `object_id`, `detail`). |
| Cycle (چرخه) | Planned: a round of a multi-rater evaluation (e.g. 180/360) from draft to archive. Not yet modelled. |
| RaterGroup (گروه ارزیاب) | Planned: self, manager, peer, direct report, customer groups with weights and minimum counts. Not yet modelled. |
| Competency (شایستگی) / Behavior | Planned: competency framework, observable behaviors, role questions, BARS scale, reverse-scored items. Not yet modelled. |
| Assignment (تکلیف) | Planned: rater → subject relationship for a cycle with a role. Not yet modelled. |
| Scoring policy | Planned: versioned rules for normalization, weighting, coverage threshold and suppression. Not yet modelled. |
| Identity mode | Planned/partly present: identified, confidential (trackable with restricted access) and anonymous (no link between identity and response). |
| Collector / Campaign (کمپین) | Planned: a distribution channel (link, QR, email, embed) bound to a form version; currently participants and invitations attach directly to a survey. |

## Status legend used in docs

- **confirmed** — implemented and covered by tests or observed evidence.
- **partial** — some pieces exist, gaps documented.
- **missing** — not implemented.
- **blocked** — needs an external prerequisite (server, domain, SMTP, provider key).
