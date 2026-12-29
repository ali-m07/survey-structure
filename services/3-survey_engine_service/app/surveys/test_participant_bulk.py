import csv
import io
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Participant, Space
from .test_authoring import AuthoringFixture


@override_settings(SURVEY_WEB_URL="https://surveys.example.org/")
class BulkParticipantTests(AuthoringFixture, TestCase):
    def upload(self, content):
        file = SimpleUploadedFile("contacts.csv", content.encode("utf-8"), content_type="text/csv")
        return self.client.post(self.url + "participants/import/", {"file": file}, format="multipart")

    def export(self):
        response = self.client.get(self.url + "participants/export/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))

    @patch("app.surveys.services.distribution_service.send_mail")
    def test_import_4000_unique_links_and_reimport(self, send):
        content = "\ufeffName,Email\r\n" + "".join(
            f'"Team, {n}",member{n}@example.org\r\n' for n in range(4000)
        )
        result = self.upload(content)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data, {
            "created": 4000, "existing": 0, "duplicates": 0, "invalid": 0, "invalid_rows": [],
        })
        rows = self.export()
        self.assertEqual(len(rows), 4000)
        self.assertEqual(len({row["link"] for row in rows}), 4000)
        person = self.survey.participants.get(email="member0@example.org")
        self.assertEqual(rows[0]["link"], f"https://surveys.example.org/survey/{self.survey.pk}?token={person.token}")
        self.assertEqual(rows[0]["status"], "pending")
        result = self.upload(content)
        self.assertEqual(result.data["created"], 0)
        self.assertEqual(result.data["existing"], 4000)
        self.assertEqual(self.export(), rows)
        send.assert_not_called()

    def test_plain_list_and_progress(self):
        result = self.upload(" Alpha@example.org \nalPHa@example.org\ninvalid\n+safe@example.org\n")
        self.assertEqual(result.data, {
            "created": 2, "existing": 0, "duplicates": 1, "invalid": 1, "invalid_rows": [3],
        })
        first, second = self.survey.participants.order_by("pk")
        first.started_at = timezone.now()
        first.save()
        second.completed_at = timezone.now()
        second.save()
        result = self.upload("email\nalpha@example.org")
        self.assertEqual(result.data["existing"], 1)
        rows = self.export()
        self.assertEqual(rows[0]["started_at"], first.started_at.isoformat())
        self.assertEqual(rows[0]["status"], "started")
        self.assertEqual(rows[1]["status"], "completed")
        self.assertEqual(rows[1]["email"], "'+safe@example.org")

    def test_malformed_and_oversized_files_are_atomic(self):
        for content in ("email\n", 'email\ngood@example.org\n"unclosed', "valid@example.org\n" * 10001):
            self.assertEqual(self.upload(content).status_code, 400)
        self.assertFalse(Participant.objects.exists())

    def test_restricted_space_links_require_editor(self):
        space = Space.objects.create(tenant_id="a", name="Private")
        self.survey.space = space
        self.survey.save()
        space.grants.create(membership=self.member, role="viewer")
        self.assertEqual(self.upload("one@example.org").status_code, 404)
        self.assertEqual(self.client.get(self.url + "participants/export/").status_code, 404)
        self.assertFalse(Participant.objects.exists())
