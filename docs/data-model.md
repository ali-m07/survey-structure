# Data model

Current Django models live in `services/3-survey_engine_service/app/surveys/models.py`; migrations 0001–0020 are in `app/surveys/migrations/`. The diagram below shows the implemented model and the planned evaluation entities from the product brief.

## Implemented entities

```mermaid
erDiagram
    ORGANIZATION ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : joins
    ORGANIZATION ||--o{ SPACE : contains
    SPACE ||--o{ SPACE_MEMBERSHIP : grants
    MEMBERSHIP ||--o{ SPACE_MEMBERSHIP : receives
    SPACE ||--o{ SURVEY : holds
    SURVEY ||--o{ SECTION : contains
    SECTION ||--o{ QUESTION : contains
    QUESTION ||--o{ ANSWER : answered_by
    SURVEY ||--o{ SURVEY_REVISION : snapshots
    SURVEY ||--o{ PARTICIPANT : invites
    SURVEY ||--o{ SUBMISSION : collects
    PARTICIPANT ||--o{ SUBMISSION : completes
    SUBMISSION ||--o{ ANSWER : stores
    SURVEY ||--o{ RESPONSE_SESSION : partial
    SURVEY ||--o{ QUESTION_BANK_ITEM : not_linked
    SURVEY ||--o{ SAVED_REPORT_VIEW : saves
    SURVEY ||--o{ SURVEY_COMMENT : discusses
    SURVEY ||--o{ WEBHOOK : notifies
    WEBHOOK ||--o{ WEBHOOK_DELIVERY : delivers
    SURVEY ||--o{ INVITATION_BATCH : batches
```

Key fields:

- `Membership`: `user`, `tenant_id`, `role` (`admin`/`editor`/`viewer`), plus `permissions` JSON overrides (A1 permission slice).
- `Space`: `tenant_id`, `name`; unique lower(name) per tenant.
- `SpaceMembership`: `space`, `membership`, `role`, plus `permissions` JSON overrides.
- `Survey`: `tenant_id`, `space`, `created_by_id`, `title`, `description`, `status`, `settings` JSON (`language`, `welcome`, `allow_multiple`, `invitation_only`, `randomize_*`, `theme`, `partial_responses`, `required_languages`, `allow_viewer_comments`, `review`), `translations`, `starts_at`, `ends_at`, `revision`, `published_revision`.
- `SurveyRevision`: `survey`, `number`, `snapshot` JSON (full structure with question ids), `published`, `created_by_id`, `created_at`; unique `(survey, number)`.
- `Section`: `survey`, `title`, `description`, `order`, `translations`.
- `Question`: `section`, `question_text`, `question_html`, `question_type`, `is_required`, `order`, `options`, `option_ids`, `option_translations`, `validation_rules` (logic, metric, presentation, scale bounds), `translations`.
- `Participant`: `survey`, `email`, `token` (raw opaque token today), `invitation_batch`, `delivery_status`, `delivery_error`, `sent_at`, `started_at`, `completed_at`, `is_anonymous`; unique `(survey, email)`.
- `Submission`: `survey`, `participant`, `response_id` UUID (unique per survey), `submitted_at`, `ip_address`, `blockchain_hash`, `revision`, `metadata` (`response_id`, `language`).
- `Answer`: `submission`, `question`, `answer_text`, `answer_value`, `selected_option_ids`; unique `(submission, question)`.
- `ResponseSession`: `survey`, `participant`, `response_id`, `resume_token` (unique), `answers`, `page`, `language`, `revision`, `status` (`partial`/`completed`/`abandoned`), `consent`, `is_test`, `expires_at`, `completed_at`; unique `(survey, response_id)`.
- `QuestionBankItem`: `tenant_id`, `title`, `description`, `category`, `tags`, `language`, `questions`, `version`, `archived`, `created_by_id`; `QuestionBankFavorite`: `(item, user)` unique.
- `SavedReportView`: `survey`, `tenant_id`, `name`, `filters`, `columns`, `shared`, `created_by_id`; unique `(survey, name)`.
- `SurveyComment`: `survey`, `question`, `revision`, `parent` (one reply level), `body`, `status` (`open`/`resolved`), `resolved_by_id`, `resolved_at`, `created_by_id`, `created_by_name`.
- `Webhook`: `survey`, `url`, `secret`, `enabled`, `event_types`, `last_success_at`, `failure_count`, `disabled_at`, `rotated_at`.
- `WebhookDelivery`: `webhook`, `submission`, `event_id`, `event_type`, `payload_version`, `status` (`pending`/`sending`/`delivered`/`failed`/`dead`), `attempts`, `max_attempts`, `next_attempt_at`, `last_attempt_at`, `response_status`, `last_error`, `error`, `delivered_at`.
- `AuditEvent`: `tenant_id`, `user`, `action`, `object_id`, `detail` JSON, `created_at`.
- `InvitationBatch`: `survey`, `owner`, `provider`, `html`, `created_at`.

## Tenant isolation

- `tenant_id` is a `CharField` on tenant-scoped tables; queries always scope through `apis/access.py` (`allowed_surveys`, `allowed_spaces`, `organization_member`) which derives the tenant from `Membership` and the `X-Tenant-ID` header.
- Child rows are reached through parent scoping (`section__survey__tenant_id`, `submission__survey__tenant_id`) or explicit survey filters; `ScopedViewSet` applies `allowed_surveys` and optional `?survey=`/`?section=` filters.
- Known gaps: no database-level RLS; some ownership paths are indirect (`Answer → Submission → Survey`). Cross-tenant tests exist for spaces, memberships, bank items, comments and explorer endpoints.

## Planned entities (not yet implemented)

Per the product brief §11, the evaluation platform needs: `Project`, `Form`/`FormVersion`, `Campaign`/`Collector`, `Cycle`/`Round`, `ReviewSubject`, `RaterGroup`, `Nomination`, `Assignment`, `Invitation`/`Reminder`/`Delivery`, `Quota`/`Reservation`, `Attachment`, `QualityFlag`, `IdentityVault`, `Competency`/`Behavior`/`RoleQuestionMap`, `ScoringPolicyVersion`, `PrivacyPolicyVersion`, `ScoreRun`, `Aggregate`, `SuppressionDecision`, `ReportSnapshot`, `Approval`, `Release`, `DevelopmentPlan`/`Goal`/`CheckIn`, `Case`/`Appeal`/`Calibration`, `Outbox`, `ExportJob`, `RetentionRule`, `Entitlement`, `UsageEvent`. Each needs its own migration and backward-compatible mapping from `Survey`/`Submission` where relevant.

## Migration rules

- Generate migrations with `USE_SQLITE=True DEBUG=True SECRET_KEY=test .venv/Scripts/python.exe manage.py makemigrations surveys` and verify `makemigrations --check --dry-run` is clean.
- Additive fields default safely; never widen access during a migration. Each migration must apply to an empty database and to a copy of the previous schema.
