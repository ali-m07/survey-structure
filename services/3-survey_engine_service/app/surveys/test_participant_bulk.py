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

    def export(self, query=""):
        response = self.client.get(self.url + "participants/export/" + query)
        self.assertEqual(response.status_code, 200, response.content)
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
            "total_rows": 4000, "valid": 4000, "created": 4000, "existing": 0, "duplicates": 0, "invalid": 0, "invalid_rows": [],
        })
        rows = self.export()
        self.assertEqual(len(rows), 4000)
        # The default export is a contact report: no link column, no raw token.
        self.assertEqual(list(rows[0].keys()), ["email", "status", "started_at", "completed_at"])
        self.assertNotIn("token=", self.client.get(self.url + "participants/export/").content.decode())
        # The rotate-confirmed export reissues every link exactly once.
        links = self.export("?rotate=1&confirm=1")
        self.assertEqual(len({row["link"] for row in links}), 4000)
        person = self.survey.participants.get(email="member0@example.org")
        self.assertIsNone(person.token)
        self.assertIn("token=", links[0]["link"])
        self.assertEqual(links[0]["status"], "pending")
        # Rotation without confirmation is refused.
        self.assertEqual(self.client.get(self.url + "participants/export/?rotate=1").status_code, 400)
        result = self.upload(content)
        self.assertEqual(result.data["created"], 0)
        self.assertEqual(result.data["existing"], 4000)
        self.assertEqual(self.export(), rows)
        send.assert_not_called()

    def test_plain_list_and_progress(self):
        result = self.upload(" Alpha@example.org \nalPHa@example.org\ninvalid\n+safe@example.org\n")
        self.assertEqual(result.data, {
            "total_rows": 4, "valid": 2, "created": 2, "existing": 0, "duplicates": 1, "invalid": 1, "invalid_rows": [3],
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

    def preview(self, content):
        file = SimpleUploadedFile("preview.csv", content.encode("utf-8"), content_type="text/csv")
        return self.client.post(self.url + "participants/preview/", {"file": file}, format="multipart")

    def test_preview_is_read_only_and_matches_commit(self):
        self.upload("present@example.org")
        source = "Person;email\n1;present@example.org\n2;new@example.org\n3;NEW@example.org\n4;bad"
        preview = self.preview(source)
        self.assertEqual(preview.status_code, 200)
        self.assertIn("no-store", preview["Cache-Control"])
        self.assertEqual(self.survey.participants.count(), 1)
        self.assertEqual(preview.data["new"], 1)
        self.assertEqual([row["status"] for row in preview.data["sample"]],
                         ["existing", "new", "duplicate", "invalid"])
        result = self.upload(source)
        for key in ["valid", "existing", "invalid", "invalid_rows", "duplicates", "total_rows"]:
            self.assertEqual(preview.data[key], result.data[key])
        self.assertEqual(result.data["created"], preview.data["new"])

    def test_identity_and_invitation_permissions(self):
        self.upload("member@example.org")
        for key in ("view_identity", "view_invitations"):
            self.member.permissions = {key: False}
            self.member.save()
            self.assertEqual(self.preview("new@example.org").status_code, 403)
            self.assertEqual(self.upload("new@example.org").status_code, 403)
            self.assertEqual(self.client.get(self.url + "participants/export/").status_code, 403)
        self.assertNotIn("token", self.client.get(self.url + "participants/tracking/").data["results"][0])
        person = self.survey.participants.get()
        self.assertNotIn("token", self.client.get(f"/api/v1/survey/participants/{person.id}/").data)
