import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Membership, Question, ResponseSession, RetentionRule, Section, Submission, Survey
from .services import uploads
from .services.retention import purge_expired
from .upload_models import ResponseUpload


API = "/api/v1/survey/"
ROOT = API + "uploads/"


class UploadTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(override_settings(SURVEY_UPLOAD_ROOT=tmp.name, SURVEY_UPLOAD_SCANNER=sys.executable))
        self.scanner = self.enterContext(patch.object(uploads, "scan", return_value=True))
        self.survey = Survey.objects.create(title="Files", tenant_id="a", status="active", published_revision=1)
        self.question = Question.objects.create(section=Section.objects.create(survey=self.survey, title="X"),
                                                question_type="file_upload", question_text="Evidence", is_required=True)
        self.session = ResponseSession.objects.create(
            survey=self.survey, revision=1, response_id=uuid4(), resume_token="private",
            expires_at=timezone.now() + timedelta(hours=1))
        self.client = APIClient()
        self.public = f"{API}public/surveys/{self.survey.pk}/"
        self.url = f"{ROOT}{self.survey.pk}/sessions/{self.session.response_id}/"

    def member(self, name, tenant="a"):
        user = User.objects.create_user(name)
        Membership.objects.create(user=user, tenant_id=tenant, role="admin")
        client = APIClient()
        client.force_authenticate(user)
        return client

    def post(self, name="file.txt", content=b"evidence", token="private"):
        return self.client.post(self.url, {"file": SimpleUploadedFile(name, content),
                                          "question": self.question.pk}, HTTP_X_RESUME_TOKEN=token)

    def upload(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["upload_id"]

    def submit(self, key, session=None):
        session = session or self.session
        return self.client.post(self.public + "submit/", {
            "response_id": str(session.response_id), "resume_token": session.resume_token,
            "answers": [{"question": self.question.pk, "answer_value": {"upload_id": key}}],
        }, format="json")

    def test_submit_and_download_tickets_bound_to_admin_and_rechecked(self):
        key = self.upload()
        admin = self.member("admin")
        url = ROOT + key + "/"
        self.assertEqual(admin.post(url + "authorize/").status_code, 404)
        result = self.submit(key)
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(self.member("other", "b").post(url + "authorize/").status_code, 404)
        ticket = admin.post(url + "authorize/").data
        self.assertEqual(self.member("colleague").post(url + "download/", ticket).status_code, 403)
        self.assertIn(self.client.post(url + "download/", ticket).status_code, [401, 403])
        response = admin.post(url + "download/", ticket)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"evidence")
        Membership.objects.filter(user__username="admin").update(permissions={"export": False})
        self.assertEqual(admin.post(url + "download/", ticket).status_code, 403)

    def test_draft_requires_an_owned_clean_file(self):
        key = self.upload()
        url = self.public + f'sessions/{self.session.response_id}/'
        def save(upload_id):
            return self.client.put(url, {'answers': {str(self.question.pk): {'upload_id': upload_id}}},
                                   format='json', HTTP_X_RESUME_TOKEN='private')
        self.assertEqual(save(key).status_code, 200)
        self.assertEqual(save(str(uuid4())).status_code, 400)
        self.session.refresh_from_db()
        self.assertEqual(self.session.answers[str(self.question.pk)]['upload_id'], key)

    def test_duplicate_response_id_is_not_a_session_credential(self):
        body = {"response_id": str(self.session.response_id)}
        url = self.public + "sessions/"
        self.assertEqual(self.client.post(url, body, format="json").status_code, 403)
        self.assertEqual(self.client.post(url, body, format="json", HTTP_X_RESUME_TOKEN="private").status_code, 200)
        self.assertEqual(self.post(token="wrong").status_code, 403)
        key = self.upload()
        other = ResponseSession.objects.create(survey=self.survey, revision=1, response_id=uuid4(),
                                               resume_token="other", expires_at=self.session.expires_at)
        self.assertEqual(self.submit(key, other).status_code, 400)
        self.assertFalse(Submission.objects.exists())

    def test_rejected_upload_not_reusable(self):
        self.scanner.return_value = False
        self.assertEqual(self.post().status_code, 422)
        self.assertEqual(self.submit(str(ResponseUpload.objects.get().pk)).status_code, 400)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_fail_closed(self):
        with override_settings(SURVEY_UPLOAD_SCANNER=""):
            self.assertEqual(self.client.get(ROOT + "limits/").data, {"enabled": False})
            self.assertEqual(self.post().status_code, 503)
        self.scanner.side_effect = uploads.UploadUnavailable()
        self.assertEqual(self.post().status_code, 503)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_quota_validation_and_abort(self):
        self.assertEqual(self.post(name="bad.pdf").status_code, 400)
        self.assertEqual(self.post(content=b"\xff").status_code, 400)
        with override_settings(SURVEY_UPLOAD_QUOTA_BYTES=8):
            key = self.upload()
            self.assertEqual(self.post().status_code, 400)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.delete(self.url + key + "/", HTTP_X_RESUME_TOKEN="private").status_code, 204)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_retention_scrubs_objects_for_redacted_answers(self):
        self.assertEqual(self.submit(self.upload()).status_code, 201)
        RetentionRule.objects.create(tenant_id="a", applies_to=["answers"], keep_days=1)
        with self.captureOnCommitCallbacks(execute=True):
            purge_expired(now=timezone.now() + timedelta(days=3))
        self.assertFalse(ResponseUpload.objects.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_abandoned_cleanup(self):
        key = self.upload()
        ResponseSession.objects.update(status="abandoned")
        call_command("cleanup_response_uploads", dry_run=True)
        self.assertTrue(uploads.object_path(key).is_file())
        with self.captureOnCommitCallbacks(execute=True):
            call_command("cleanup_response_uploads")
        self.assertFalse(uploads.object_path(key).exists())
