import uuid
from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Answer, ResponseSession, Submission
from .test_authoring import AuthoringFixture


class ResponseSessionTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.survey.status = "active"
        self.survey.published_revision = self.survey.revision
        self.survey.settings = {
            "partial_responses": {
                "enabled": True,
                "consent_text": {"fa": "ذخیره پاسخ ناقص", "en": "Save partial response"},
                "retention_hours": 24,
                "expiration_days": 7,
            }
        }
        self.survey.save()
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.sessions = self.public + "sessions/"
        self.guest = APIClient()
        self.response_id = str(uuid.uuid4())

    def create(self, client=None, **body):
        payload = {"response_id": self.response_id, "consent": True, **body}
        return (client or self.guest).post(self.sessions, payload, format="json")

    def detail(self, response_id=None):
        return f"{self.sessions}{response_id or self.response_id}/"

    def test_create_session_requires_consent_when_configured(self):
        missing = self.guest.post(self.sessions, {"response_id": self.response_id}, format="json")
        self.assertEqual(missing.status_code, 400, missing.data)
        self.assertEqual(ResponseSession.objects.count(), 0)
        created = self.create()
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["response_id"], self.response_id)
        self.assertEqual(created.data["status"], "partial")
        self.assertEqual(created.data["revision"], self.survey.published_revision)
        session = ResponseSession.objects.get(response_id=self.response_id)
        self.assertEqual(session.resume_token, created.data["resume_token"])
        self.assertGreaterEqual(len(session.resume_token), 32)
        self.assertTrue(session.consent)
        self.assertEqual(session.language, "fa")
        self.assertTrue(session.expires_at > timezone.now())

    def test_create_session_is_idempotent(self):
        first = self.create()
        second = self.create()
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.data["resume_token"], second.data["resume_token"])
        self.assertEqual(ResponseSession.objects.count(), 1)

    def test_partial_save_is_idempotent_and_resumes_in_another_browser(self):
        token = self.create().data["resume_token"]
        url = self.detail()
        body = {"answers": {str(self.score.pk): 7}, "page": 2, "language": "en"}
        first = self.guest.put(url, body, format="json", HTTP_X_RESUME_TOKEN=token)
        second = self.guest.put(url, body, format="json", HTTP_X_RESUME_TOKEN=token)
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.data["status"], "partial")
        session = ResponseSession.objects.get(response_id=self.response_id)
        self.assertEqual(session.answers, {str(self.score.pk): 7})
        self.assertEqual((session.page, session.language), (2, "en"))

        other_browser = APIClient()
        resumed = other_browser.get(url, {"resume_token": token})
        self.assertEqual(resumed.status_code, 200, resumed.data)
        self.assertEqual(resumed.data["answers"], {str(self.score.pk): 7})
        self.assertEqual(resumed.data["page"], 2)
        self.assertEqual(resumed.data["language"], "en")
        self.assertEqual(resumed.data["revision"], self.survey.published_revision)

    def test_token_and_question_validation(self):
        token = self.create().data["resume_token"]
        url = self.detail()
        self.assertEqual(self.guest.get(url, {"resume_token": "wrong"}).status_code, 403)
        self.assertEqual(self.guest.get(url).status_code, 403)
        self.assertEqual(
            self.guest.put(url, {"answers": {str(self.score.pk): 5}}, format="json", HTTP_X_RESUME_TOKEN="wrong").status_code,
            403,
        )
        for invalid in ({"9"*100: 1}, {"²": 1}, {str(self.score.pk): 1, "0"+str(self.score.pk): 2}):
            result = self.guest.put(url, {"answers": invalid}, format="json", HTTP_X_RESUME_TOKEN=token)
            self.assertEqual(result.status_code, 400)
        unknown = self.guest.put(url, {"answers": {"999999": 5}}, format="json", HTTP_X_RESUME_TOKEN=token)
        self.assertEqual(unknown.status_code, 400)
        self.assertEqual(ResponseSession.objects.get(response_id=self.response_id).answers, {})
        self.assertEqual(self.guest.get(self.detail(str(uuid.uuid4())), {"resume_token": token}).status_code, 404)

    def test_submit_with_resume_token_finalizes_once_and_clears_answers(self):
        token = self.create().data["resume_token"]
        self.guest.put(
            self.detail(), {"answers": {str(self.score.pk): 8}, "page": 1},
            format="json", HTTP_X_RESUME_TOKEN=token,
        )
        payload = {
            "response_id": self.response_id,
            "resume_token": token,
            "answers": [{"question": self.score.pk, "value": 9}],
        }
        first = self.guest.post(self.public + "submit/", payload, format="json")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data["status"], "completed")
        session = ResponseSession.objects.get(response_id=self.response_id)
        self.assertEqual(session.status, "completed")
        self.assertEqual(session.answers, {})
        self.assertIsNotNone(session.completed_at)
        self.assertEqual(Submission.objects.count(), 1)
        self.assertEqual(Answer.objects.count(), 1)

        retry = self.guest.post(self.public + "submit/", payload, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data["id"], first.data["id"])
        self.assertEqual(Submission.objects.count(), 1)

        self.assertEqual(
            self.guest.put(self.detail(), {"answers": {str(self.score.pk): 3}}, format="json", HTTP_X_RESUME_TOKEN=token).status_code,
            409,
        )
        done = self.guest.get(self.detail(), {"resume_token": token})
        self.assertEqual(done.status_code, 200)
        self.assertEqual(done.data, {"status": "completed", "submission_id": first.data["id"]})

    def test_submit_rejects_wrong_resume_token(self):
        self.create()
        response = self.guest.post(self.public + "submit/", {
            "response_id": self.response_id, "resume_token": "bad",
            "answers": [{"question": self.score.pk, "value": 9}],
        }, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Submission.objects.count(), 0)
        self.assertEqual(ResponseSession.objects.get(response_id=self.response_id).status, "partial")

    def test_expired_session_is_gone_and_purge_abandons_it(self):
        token = self.create().data["resume_token"]
        self.guest.put(self.detail(), {"answers": {str(self.score.pk): 6}}, format="json", HTTP_X_RESUME_TOKEN=token)
        ResponseSession.objects.filter(response_id=self.response_id).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        self.assertEqual(self.guest.get(self.detail(), {"resume_token": token}).status_code, 410)
        self.assertEqual(
            self.guest.put(self.detail(), {"answers": {str(self.score.pk): 2}}, format="json", HTTP_X_RESUME_TOKEN=token).status_code,
            410,
        )
        output = StringIO()
        call_command("purge_response_sessions", stdout=output)
        session = ResponseSession.objects.get(response_id=self.response_id)
        self.assertEqual(session.status, "abandoned")
        self.assertEqual(session.answers, {})
        self.assertIn("Purged 1", output.getvalue())

    def test_withdraw_deletes_partial_answers(self):
        token = self.create().data["resume_token"]
        self.guest.put(self.detail(), {"answers": {str(self.score.pk): 6}}, format="json", HTTP_X_RESUME_TOKEN=token)
        withdrawn = self.guest.delete(self.detail() + f"?resume_token={token}")
        self.assertEqual(withdrawn.status_code, 200, withdrawn.data)
        session = ResponseSession.objects.get(response_id=self.response_id)
        self.assertEqual((session.status, session.answers), ("abandoned", {}))
        self.assertEqual(self.guest.get(self.detail(), {"resume_token": token}).status_code, 410)

    def test_funnel_reconciles_and_excludes_test_sessions(self):
        legacy = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        Answer.objects.create(submission=legacy, question=self.score, answer_value=9)

        partial_id = str(uuid.uuid4())
        self.guest.post(self.sessions, {"response_id": partial_id, "consent": True}, format="json")
        partial_token = ResponseSession.objects.get(response_id=partial_id).resume_token
        self.guest.put(
            self.detail(partial_id), {"answers": {str(self.score.pk): 7}},
            format="json", HTTP_X_RESUME_TOKEN=partial_token,
        )

        completed_id = str(uuid.uuid4())
        completed_token = self.create(response_id=completed_id).data["resume_token"]
        submitted = self.guest.post(self.public + "submit/", {
            "response_id": completed_id, "resume_token": completed_token,
            "answers": [{"question": self.score.pk, "value": 9}],
        }, format="json")
        self.assertEqual(submitted.status_code, 201, submitted.data)

        abandoned_id = str(uuid.uuid4())
        abandoned_token = self.create(response_id=abandoned_id).data["resume_token"]
        self.guest.delete(self.detail(abandoned_id) + f"?resume_token={abandoned_token}")

        expired_id = str(uuid.uuid4())
        self.create(response_id=expired_id)
        ResponseSession.objects.filter(response_id=expired_id).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )

        test_id = str(uuid.uuid4())
        self.create(response_id=test_id, is_test=True)
        self.guest.post(self.public + "submit/", {
            "response_id": test_id, "answers": [{"question": self.score.pk, "value": 1}],
        }, format="json")

        report = self.client.get(self.url + "funnel/")
        self.assertEqual(report.status_code, 200, report.data)
        data = report.data
        self.assertEqual(data["started"], 5)
        self.assertEqual(data["partial"], 1)
        self.assertEqual(data["completed"], 2)
        self.assertEqual(data["abandoned"], 2)
        self.assertEqual(data["expired"], 1)
        self.assertAlmostEqual(data["conversion_rate"], 2 / 5)
        self.assertEqual(data["questions"], [{
            "id": self.score.pk, "text": "Recommend?", "drop_off": 2,
        }])
        self.assertEqual(data["partial"] + data["completed"] + data["abandoned"], data["started"])

        stats = self.client.get(self.url + "statistics/")
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.data["partial"], 1)

    def test_funnel_is_readable_for_viewers(self):
        self.member.role = "viewer"
        self.member.save()
        report = self.client.get(self.url + "funnel/")
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data["started"], 0)
        self.assertEqual(report.data["conversion_rate"], 0)
