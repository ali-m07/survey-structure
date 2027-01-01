"""QA concurrency/retry spot-audits (sequential simulations).

SQLite-safe sequential checks for the retry contracts of the submit path:
duplicate response_id, stale resume token, and the old-token-dies/new-token-
works rotation invariant. The last class is a real threaded race guarded like
``test_authoring.ConcurrentAuthoringTests`` — it only runs on PostgreSQL,
where row-level contention and the unique-constraint fallback can actually
happen (SQLite serializes writers, so the sequential classes above are the
honest simulation there).

Existing suites already cover, and are only verified here (not duplicated):
* duplicate participant import of the same file — ``test_participant_bulk.py``
  (``test_import_4000_unique_links_and_reimport`` re-imports the same 4000-row
  CSV and asserts ``created == 0`` / ``existing == 4000``);
* quota last-slot — ``test_quotas.py``
  (``test_last_slot_two_distinct_submissions_yield_one_success``);
* MFA TOTP replay — ``test_admin_mfa.py``
  (``test_replay_is_rejected_and_last_used_marker_blocks_earlier_steps``,
  ``test_verify_rejects_replayed_code`` and the login-flow replay tests);
* outbox dedupe — ``test_delivery_outbox.py``
  (``test_enqueue_dedupes_and_reuses_rows``).
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import monotonic
from unittest import skipUnless
from uuid import uuid4

from django.core.cache import cache
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient, APIRequestFactory

from .models import Participant, ResponseSession, Submission
from .test_authoring import AuthoringFixture


class RetryFixture(AuthoringFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.survey.status = "active"
        self.survey.published_revision = self.survey.revision
        self.survey.settings = {
            "partial_responses": {"enabled": True, "expiration_days": 7},
        }
        self.survey.save()
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.guest = APIClient()

    def submit(self, response_id, token=None, resume_token=None, value=8):
        payload = {
            "response_id": str(response_id),
            "answers": [{"question": self.score.pk, "value": value}],
        }
        if token is not None:
            payload["token"] = token
        if resume_token is not None:
            payload["resume_token"] = resume_token
        return self.guest.post(self.public + "submit/", payload, format="json")


class SubmitIdempotencyTests(RetryFixture, TestCase):
    def test_same_response_id_twice_yields_one_submission_and_one_receipt(self):
        response_id = uuid4()
        first = self.submit(response_id)
        self.assertEqual(first.status_code, 201, first.data)
        retry = self.submit(response_id)
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["id"], first.data["id"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(Submission.objects.get().response_id, response_id)

    def test_stale_resume_token_is_rejected_without_side_effects(self):
        response_id = uuid4()
        created = self.guest.post(
            self.public + "sessions/", {"response_id": str(response_id), "consent": True},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        rejected = self.submit(response_id, resume_token="stale-token")
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(Submission.objects.count(), 0)
        self.assertEqual(ResponseSession.objects.get(response_id=response_id).status, "partial")


@override_settings(SURVEY_WEB_URL="https://surveys.example.org/")
class RotationRetryTests(RetryFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.settings["invitation_only"] = True
        self.survey.save()

    def test_submit_after_rotation_rejects_old_token_and_accepts_new(self):
        person = Participant.objects.create(
            survey=self.survey, email="rotate@example.org", token="old-raw-token"
        )
        response_id = uuid4()
        session = self.guest.post(self.public + "sessions/", {
            "response_id": str(response_id), "token": "old-raw-token", "consent": True,
        }, format="json")
        self.assertEqual(session.status_code, 201, session.data)
        self.assertEqual(ResponseSession.objects.get().participant_id, person.pk)

        rotated = self.client.post(
            f"/api/v1/survey/participants/{person.pk}/rotate/", {}, format="json"
        )
        self.assertEqual(rotated.status_code, 200, rotated.data)
        new_token = rotated.data["link"].split("token=")[1]
        person.refresh_from_db()
        self.assertIsNone(person.token)

        # The old link is dead: submitting with it is refused exactly like an
        # unknown token, and the saved session is untouched.
        old = self.submit(response_id, token="old-raw-token", resume_token=session.data["resume_token"])
        self.assertEqual(old.status_code, 400, old.data)
        self.assertEqual(Submission.objects.count(), 0)
        self.assertEqual(ResponseSession.objects.get().status, "partial")

        # The new link completes the same saved session exactly once.
        fresh = self.submit(response_id, token=new_token, resume_token=session.data["resume_token"])
        self.assertEqual(fresh.status_code, 201, fresh.data)
        again = self.submit(response_id, token=new_token, resume_token=session.data["resume_token"])
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data["id"], fresh.data["id"])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(Submission.objects.get().participant_id, person.pk)
        self.assertEqual(ResponseSession.objects.get().status, "completed")


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row contention")
class ConcurrentDuplicateSubmitTests(RetryFixture, TransactionTestCase):
    """Two threads submit the same response_id at the same instant.

    Contract: exactly one 201, the loser returns the winner's receipt (200)
    with the same id, and only one Submission row exists — either through the
    fast previous-row path or the unique-constraint fallback.
    """

    def test_concurrent_same_response_id_creates_exactly_one_submission(self):
        from .apis.public import submit as submit_view

        response_id = str(uuid4())
        payload = {
            "response_id": response_id,
            "answers": [{"question": self.score.pk, "value": 8}],
        }
        start = Barrier(2)

        def race():
            try:
                start.wait(timeout=10)
                request = APIRequestFactory().post(
                    self.public + "submit/", payload, format="json"
                )
                response = submit_view(request, self.survey.pk)
                return response.status_code, response.data.get("id")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(race)
            second = pool.submit(race)
            results = sorted(
                [first.result(timeout=30), second.result(timeout=30)],
                key=lambda item: item[0],
            )

        self.assertEqual([status for status, _ in results], [200, 201], results)
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(str(Submission.objects.get().response_id), response_id)
        # The losing retry must not have consumed quota or duplicated answers.
        self.assertEqual(Submission.objects.get().answers.count(), 1)
