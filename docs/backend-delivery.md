# Backend delivery and validation

All routes use /api/v1/survey/. Apply migrations through 0044 before enabling these endpoints. The two 0040 migrations share a parent and converge at 0043. Back up first. For rollback restore the prior application with the additive schema left in place. Reversing the migrations drops business records.

- A1-3. Get surveys/unowned/ and surveys/{id}/owner-candidates/. POST owner.user_id, optional space.id and reason to surveys/{id}/ownership/preview/. Confirm with the returned version at ownership/commit/. A 409 means state changed. A 410 requires a fresh preview from the same actor. Grants are shared across workers.
- X-4. For an active published form explicitly configured with offline=true, GET public/surveys/{id}/offline/ with any required invitation token. POST the ticket, same token, response_id UUID and answers to public/surveys/{id}/sync/. Tickets expire after 24 hours. Keep the same UUID on retries and delete local data only after receiving a completed receipt. Stop on 409 for manual review. Sensitive forms must stay offline-disabled. This delivers the server protocol only.
- X-9. Use exams/surveys/{id}/config/ and items/ to author an exam. Use invitation-only mode and supply invitation_token on start and submit for per-person limits. Anonymous tokens only identify a client. Treat attempt URLs as credentials. See test_exams.py for scoring, release and revocation flows.
- X-10. operations/cases/ handles staged quorum approvals with version checks. operations/notifications/ exposes inbox events. operations/track/ returns limited public status. Attachments are private UTF-8 text only. No external notification provider is invoked.
- X-11. panel/members/, panel/self/, panel/members/{id}/points/ and panel/surveys/{id}/sample/ control consent, point reversals and sampling. Preview sampling before committing. Member credentials must be delivered privately. Issuing links does not send mail.
- X-12. POST studies/{survey_id}/{method}/ for concept, gabor, westendorp, maxdiff or conjoint. Analyst-supplied batches are stateless. Each method requires STUDY_<UPPERCASE_METHOD>_ENABLED=1 in the API environment. Leave disabled pending independent validation. Synthetic fixtures in test_studies.py are regression checks.
- X-13. GET billing/?period=YYYY-MM as tenant admin. PUT requires an authenticated platform superuser who is also that tenant's admin. Use version 0 to initialize and the returned version for changes. Example body below. No subscription preserves legacy behavior. Without a submission rate an enrolled tenant cannot accept responses. Thresholds are monthly submission counts. Audit events and invoice flags signal soft caps. Rates are snapshotted on use. For consulting, sampling and design POST resource and unique operation to billing/services/. Simulated ledger events at billing/simulate/ require BILLING_SIMULATION=True on isolated installations only. Keep disabled in production. No real charges or external provider calls.

~~~json
{"plan":"Team","version":0,"state":"active","terms":{"currency":"EUR","zone":"UTC","soft":800,"hard":1000,"rates":{"submission":"0.05","design":"100"}}}
~~~

Staging, backup recovery, external destinations and the 100/200-client performance budgets still require an independent deployment. Do not mark cross-stack stories closed on backend tests alone.

PostgreSQL integration run through migration 0044: 605 tests discovered, 604 passed, one skipped because cryptography was installed. Includes concurrent submission, final approval, exam, usage and ownership tests.

## Private response attachments (issue 19)

Apply migration 0045. Keep the feature off until private storage, a maintained antivirus engine and a compatible respondent UI are available. Voice recording remains disabled. The default API image does not install ClamAV.

For a controlled installation build the API and jobs image with /usr/bin/clamscan and a current signature database, and provide a dedicated persistent directory owned by the non-root survey user, mode 0700, outside any public media, static and source roots. Set PRIVATE_RESPONSE_DIR to its absolute host path and merge deployment/compose.uploads.yml after docker-compose.yml. The directory must be exclusive to this deployment. API and jobs need the same volume. Include it in protected backups. Test scanner failures and cleanup before rollout. The limits endpoint checks configuration, not signature freshness.

1. GET uploads/limits/. Hide the control if disabled. By default plain UTF-8 TXT and PDF are accepted up to 5 MiB with 100 MiB per survey. File questions require an online non-anonymous form with linked partial sessions enabled.
2. POST public/surveys/{id}/sessions/ with the response UUID and any required consent and invitation. Preserve the returned resume_token securely. Retrying a session start on file forms requires X-Resume-Token.
3. POST multipart file and question to uploads/{survey_id}/sessions/{response_id}/ with X-Resume-Token and, for invitations, X-Invitation-Token. Only a 201 clean result may be bound. Use DELETE on the same route plus {upload_id}/ to abort before submission.
4. Submit the normal answers array with answer_value set to {"upload_id":"<UUID>"} and the session and invitation credentials. Exports contain an opaque reference, never a public URL.
5. An authenticated member with response and export rights can POST uploads/{upload_id}/authorize/ then POST uploads/{upload_id}/download/ with the returned ticket within 60 seconds. Rights are checked again at download.
6. Submitted files expire after SURVEY_UPLOAD_RETENTION_DAYS (default 90) or earlier on answer redaction or submission deletion. The jobs process runs cleanup hourly when storage is configured. Review pending removals via python manage.py cleanup_response_uploads --dry-run. Rejected, abandoned and stale orphan files are covered.

Tests use isolated files and controlled scanner outcomes. Production scanner operation and browser upload progress are not certified by these tests.

PostgreSQL integration through 0045 ran 612 tests, 611 passed and one conditional backup test skipped. After adding draft ownership checks all 16 upload and retention tests passed against PostgreSQL.
