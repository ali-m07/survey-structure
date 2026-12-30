from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from .models import Participant, ResponseSession, Submission
from .test_authoring import AuthoringFixture


class TrackingStatesFixtureTests(AuthoringFixture, TestCase):
    """4000-row reference fixture: 1000 invited, 500 opened, 500 in progress, 2000 completed."""

    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.save()
        self.track = self.url + "participants/tracking/"

    def test_4000_row_fixture(self):
        now = timezone.now()
        people = []
        for index in range(4000):
            person = Participant(
                survey=self.survey,
                email=f"person{index}@example.org",
                token=str(uuid4()),
                delivery_status="sent",
                sent_at=now,
            )
            if index >= 1000:
                person.started_at = now  # opened, in progress or completed
            if index >= 2000:
                person.completed_at = now
            people.append(person)
        Participant.objects.bulk_create(people, batch_size=500)
        pks = list(self.survey.participants.order_by("pk").values_list("pk", flat=True))
        ResponseSession.objects.bulk_create([
            ResponseSession(
                survey=self.survey, participant_id=pk, response_id=uuid4(),
                resume_token=str(uuid4()), status="partial", answers={"1": "partial"},
                expires_at=now + timedelta(hours=4),
            )
            for pk in pks[1500:2000]
        ], batch_size=500)
        Submission.objects.bulk_create([
            Submission(survey=self.survey, participant_id=pk, response_id=uuid4())
            for pk in pks[2000:]
        ], batch_size=500)

        report = self.client.get(self.track).data
        self.assertEqual(report["states"], {
            "revoked": 0,
            "declined": 0,
            "completed": 2000,
            "expired": 0,
            "in_progress": 500,
            "opened": 500,
            "invited": 1000,
            "not_delivered": 0,
        })
        self.assertEqual(sum(report["states"].values()), 4000)
        self.assertEqual(report["total"], 4000)
        self.assertEqual(report["denominator"], 4000)
        self.assertEqual(report["excluded"], 0)
        self.assertEqual(report["completion_rate"], 0.5)
        self.assertEqual(report["sessions_partial"], 500)
        self.assertEqual(report["sessions_started"], 500)

        for state, expected in (("completed", 2000), ("in_progress", 500), ("opened", 500), ("invited", 1000)):
            page = self.client.get(self.track, {"state": state}).data
            self.assertEqual(page["count"], expected, state)
            self.assertEqual(len(page["results"]), 50)
            self.assertTrue(all(row["state"] == state for row in page["results"]), state)
        # Legacy status filters still reconcile with the exclusive counts.
        self.assertEqual(self.client.get(self.track, {"status": "pending"}).data["count"], 1000)
        self.assertEqual(self.client.get(self.track, {"status": "started"}).data["count"], 1000)
        self.assertEqual(self.client.get(self.track, {"status": "completed"}).data["count"], 2000)


class TrackingStateEdgeTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.save()
        self.track = self.url + "participants/tracking/"
        self.now = timezone.now()

    def add(self, email, **values):
        return self.survey.participants.create(email=f"{email}@example.org", token=str(uuid4()), **values)

    def test_not_delivered_is_excluded_and_empty_denominator_is_not_calculable(self):
        self.add("pending")
        self.add("failed", delivery_status="failed")
        report = self.client.get(self.track).data
        self.assertEqual(report["states"]["not_delivered"], 2)
        self.assertEqual(report["excluded"], 2)
        self.assertEqual(report["denominator"], 0)
        self.assertIsNone(report["completion_rate"])

    def test_expired_revoked_and_opened_priority(self):
        self.survey.ends_at = self.now - timedelta(minutes=1)
        self.survey.save()
        self.add("revoked", delivery_status="revoked", sent_at=self.now)
        self.add("done", delivery_status="sent", sent_at=self.now, started_at=self.now, completed_at=self.now)
        self.add("never", delivery_status="failed")
        self.add("reached", delivery_status="sent", sent_at=self.now, started_at=self.now)
        report = self.client.get(self.track).data
        self.assertEqual(report["states"]["revoked"], 1)
        self.assertEqual(report["states"]["completed"], 1)
        self.assertEqual(report["states"]["not_delivered"], 1)
        self.assertEqual(report["states"]["expired"], 1)
        self.assertEqual(report["states"]["opened"], 0)
        self.assertEqual(report["denominator"], 3)
        self.assertEqual(report["completion_rate"], round(1 / 3, 4))

    def test_opening_a_link_does_not_consume_the_invite(self):
        person = self.add("scanner", delivery_status="sent", sent_at=self.now)
        self.survey.settings = {"invitation_only": True}
        self.survey.save()
        open_url = f"/api/v1/survey/public/surveys/{self.survey.pk}/open/"
        for _ in range(2):
            self.assertEqual(self.client.post(open_url, {"token": person.token}, format="json").status_code, 204)
        person.refresh_from_db()
        self.assertIsNotNone(person.started_at)
        self.assertIsNone(person.completed_at)
        self.assertEqual(person.delivery_status, "sent")
        report = self.client.get(self.track).data
        self.assertEqual(report["states"]["opened"], 1)
        self.assertEqual(report["states"]["completed"], 0)
