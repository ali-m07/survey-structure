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
