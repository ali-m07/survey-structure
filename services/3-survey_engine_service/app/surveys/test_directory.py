from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone
from .apis.directory import deliver_pending
from .models import Participant
from .test_authoring import AuthoringFixture


@override_settings(SURVEY_WEB_URL="https://survey.example.org", DIRECTORY_ORG="a", ENTRA_TENANT_ID="tenant", ENTRA_CLIENT_ID="app",
                   ENTRA_CLIENT_SECRET="fake", GRAPH_SENDER="sender@example.org")
class DirectoryTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.url += "invitations/"
        self.survey.status = "active"
        self.survey.save()

    def post(self, action, **kwargs):
        return self.client.post(self.url, {"provider":"entra", "action":action,
                                "html":'<p onclick="unsafe()">Hello</p><script>bad()</script>', **kwargs}, format="json")

    @patch("app.surveys.services.directory.entra_contacts")
    def test_scoped_contact_import(self, contacts):
        self.assertEqual(self.post("list").status_code, 403)
        self.member.role = "admin"
        self.member.save()
        with override_settings(DIRECTORY_ORG="other"):
            self.assertEqual(self.post("list").status_code, 403)
        contacts.assert_not_called()
        contacts.return_value = ["one@example.org", "ONE@example.org", "invalid"]
        addresses = self.post("list").data["addresses"]
        self.assertEqual(addresses, ["one@example.org"])
        self.assertEqual(self.post("import", addresses=addresses).data["created"], 1)
        self.assertEqual(self.post("import", addresses=addresses).data["created"], 0)
        self.assertEqual(self.post("import", addresses=["outside@example.org"]).status_code, 400)

    @patch("app.surveys.services.directory.graph_headers", return_value={})
    @patch("app.surveys.services.directory.requests.post")
    def test_preview_confirmation_and_delivery(self, post, headers):
        post.return_value.status_code = 202
        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="personal")
        Participant.objects.create(survey=self.survey, email="b@example.org", token="done", completed_at=timezone.now())
        Participant.objects.create(survey=self.survey, email="c@example.org", token="stop", delivery_status="unsubscribed")
        html = self.post("preview").data["html"]
        self.assertNotIn("onclick", html)
        self.assertNotIn("<script", html)
        self.assertEqual(self.post("send", count=1).status_code, 400)
        self.assertEqual(self.post("send", count=1, confirm=True).status_code, 202)
        self.assertEqual(self.post("send", count=1, confirm=True).status_code, 400)
        post.assert_not_called()
        deliver_pending()
        deliver_pending()
        post.assert_called_once()
        self.assertIn("token=personal", post.call_args.kwargs["json"]["message"]["body"]["content"])
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "sent")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
                       EMAIL_HOST="mail.example.org", DEFAULT_FROM_EMAIL="from@example.org")
    @patch("app.surveys.services.distribution_service.send_mail", return_value=0)
    def test_smtp_failure(self, send):
        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="personal")
        self.assertEqual(self.post("send", provider="ad", count=1, confirm=True).status_code, 202)
        deliver_pending()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "failed")
        self.assertIsNone(person.sent_at)
        self.assertIn("token=personal", send.call_args.kwargs["html_message"])
        self.assertEqual(self.post("retry", provider="ad", confirm=True).data["queued"], 1)
        self.assertEqual(self.post("retry", provider="ad", confirm=True).data["queued"], 0)

    def test_queued_delivery_waits_until_time_window(self):
        from datetime import datetime, timezone as tz

        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="personal")
        invalid = self.post("send", count=1, confirm=True, schedule={"timezone": "../invalid"})
        self.assertEqual(invalid.status_code, 400)
        result = self.post("send", count=1, confirm=True, schedule={
            "timezone": "UTC", "start_hour": 9, "end_hour": 17, "weekdays_only": True,
            "not_before": "2029-01-02T00:00:00Z",
        })
        self.assertEqual(result.status_code, 202, result.data)
        with patch("app.surveys.apis.directory.timezone.now",
                   return_value=datetime(2029, 1, 2, 7, tzinfo=tz.utc)):
            deliver_pending()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "queued")
        with patch("app.surveys.apis.directory.timezone.now",
                   return_value=datetime(2029, 1, 2, 11, tzinfo=tz.utc)), patch(
                       "app.surveys.services.distribution_service.graph_send") as dispatch:
            deliver_pending()
            deliver_pending()
            dispatch.assert_called_once()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "sent")

    @patch("app.surveys.services.distribution_service.graph_send")
    def test_worker_rechecks_revoked_queue_permission(self, send):
        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="personal")
        self.assertEqual(self.post("send", count=1, confirm=True).status_code, 202)
        self.member.permissions = {"view_invitations": False}
        self.member.save()
        deliver_pending()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "skipped")
        send.assert_not_called()

    @patch("app.surveys.services.distribution_service.graph_send")
    def test_provider_result_does_not_override_revocation(self, send):
        person = Participant.objects.create(survey=self.survey, email="a@example.org", token="personal")
        self.assertEqual(self.post("send", count=1, confirm=True).status_code, 202)
        send.side_effect = lambda *_: Participant.objects.filter(pk=person.pk).update(delivery_status="revoked")
        deliver_pending()
        person.refresh_from_db()
        self.assertEqual(person.delivery_status, "revoked")
