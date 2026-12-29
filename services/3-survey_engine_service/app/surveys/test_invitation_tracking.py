from uuid import uuid4

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Participant
from .test_authoring import AuthoringFixture


class TrackingTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.settings = {"invitation_only": True}
        self.survey.save()
        self.person = Participant.objects.create(
            survey=self.survey, email="a@example.org", token=str(uuid4())
        )
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.track = self.url + "participants/tracking/"
        self.guest = APIClient()

    def test_visit_and_completion(self):
        token = {"token": self.person.token}
        self.assertEqual(self.guest.get(self.public, token).status_code, 200)
        self.assertEqual(self.client.get(self.track).data["pending"], 1)
        self.assertEqual(self.guest.post(self.public + "open/", {"token": "bad"}).status_code, 400)
        for _ in range(2):
            self.assertEqual(self.guest.post(self.public + "open/", token, format="json").status_code, 204)
            self.person.refresh_from_db()
            self.assertIsNotNone(self.person.started_at)
            if not _:
                first = self.person.started_at
            self.assertEqual(first, self.person.started_at)
        self.assertEqual(self.client.get(self.track).data["started"], 1)
        data = {**token, "response_id": str(uuid4()), "answers": [{"question": self.score.pk, "value": 8}]}
        self.assertEqual(self.guest.post(self.public + "submit/", data, format="json").status_code, 201)
        report = self.client.get(self.track, {"status": "completed", "search": "A@EXAMPLE"}).data
        self.assertEqual((report["completed"], report["started"], report["count"]), (1, 0, 1))
        self.assertEqual(report["results"][0]["email"], self.person.email)
        self.assertEqual(self.client.get(self.track, {"status": "pending"}).data["count"], 0)

    def test_pagination_and_scope(self):
        Participant.objects.bulk_create([
            Participant(survey=self.survey, email=f"user{i}@example.org", token=str(uuid4()))
            for i in range(50)
        ])
        self.assertEqual(len(self.client.get(self.track).data["results"]), 50)
        self.assertEqual(len(self.client.get(self.track, {"page": 2}).data["results"]), 1)
        self.assertEqual(self.client.get(self.track, {"page": "bad"}).status_code, 400)
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.client.get(self.track).status_code, 403)
