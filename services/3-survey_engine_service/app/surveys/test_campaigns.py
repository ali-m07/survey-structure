from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from .models import InvitationCampaign, Survey
from .test_authoring import AuthoringFixture


@override_settings(SURVEY_WEB_URL='https://survey.example.org')
class CampaignTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.save()
        self.base = self.url + "participants/"

    def campaign(self, name):
        result = self.client.post(self.base + "campaigns/", {"name": name}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        return "?campaign=" + str(result.data["id"])

    def upload(self, scope, preview=False):
        path = "import/preview/" if preview else "import/"
        file = SimpleUploadedFile("test.csv", b"email\nA@example.org\na@example.org")
        return self.client.post(self.base + path + scope, {"file": file, "defer_links":"1"}, format="multipart")

    @patch("app.surveys.services.distribution_service.send_mail")
    @patch("app.surveys.apis.directory.capabilities", return_value={"ad":{"mail": True}})
    def test_isolated_contacts_explicit_generation_and_delivery(self, capabilities, send):
        first, second = self.campaign("Spring"), self.campaign("Summer")
        links = set()
        for scope in (first, second, ""):
            self.assertEqual(self.upload(scope, True).data["new"], 1)
            self.assertEqual(self.upload(scope).data["created"], 1)
            self.assertEqual(self.upload(scope).data["existing"], 1)
            data = self.client.get(self.base + "tracking/" + scope).data
            self.assertEqual((data["total"], data["unlinked"]), (1, 1))
            self.assertIsNone(data["results"][0]["token"])
            self.assertEqual(self.client.get(self.base + "export/" + scope).status_code, 400)
            self.assertEqual(self.client.get(self.url + "invitations/" + scope).data["eligible"], 0)
            for expected in [1, 0]:
                result = self.client.post(self.base + "generate-links/" + scope, {}, format="json")
                self.assertEqual(result.data["generated"], expected)
            token = self.client.get(self.base + "tracking/" + scope).data["results"][0]["token"]
            links.add(token)
            self.assertEqual(self.upload(scope).data["created"], 0)
            csv = self.client.get(self.base + "export/" + scope).content.decode()
            self.assertIn(token, csv)
            self.assertEqual(len(csv.splitlines()), 2)
        self.assertEqual(len(links), 3)
        result = self.client.post(self.url + "invitations/" + first,
            {"action":"send", "provider":"ad", "confirm": True, "count":1, "html":"Hi"}, format="json")
        self.assertEqual(result.status_code, 202, result.data)
        self.assertEqual(self.survey.participants.get(delivery_status="queued").campaign.name, "Spring")
        self.assertEqual(self.survey.participants.filter(delivery_status="pending").count(), 2)
        send.assert_not_called()

    def test_reject_foreign_campaign_and_duplicate_names(self):
        foreign = Survey.objects.create(title="Outside", tenant_id="other")
        outside = InvitationCampaign.objects.create(survey=foreign, name="Private")
        scope = "?campaign=" + str(outside.pk)
        self.assertEqual(self.upload(scope).status_code, 404)
        self.assertEqual(self.client.post(self.base + "generate-links/" + scope).status_code, 404)
        self.assertEqual(self.client.get(self.base + "tracking/" + scope).status_code, 404)
        self.campaign("Spring")
        result = self.client.post(self.base + "campaigns/", {"name":" spring "}, format="json")
        self.assertEqual(result.status_code, 400)
        self.assertFalse(self.survey.participants.exists())
