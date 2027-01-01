from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Membership, OperationCase, Space, SpaceMembership, Submission, Survey

ROOT = "/api/v1/survey/operations/"
CASES = ROOT + "cases/"


class OperationsFixture:
    def setUp(self):
        self.space = Space.objects.create(name="HR", tenant_id="a")
        self.survey = Survey.objects.create(space=self.space, title="Leave", tenant_id="a")
        self.ids, self.clients = [], []
        for index in range(6):
            user = User.objects.create_user(f"reviewer-{index}")
            member = Membership.objects.create(user=user, tenant_id="a" if index < 5 else "b")
            if index < 5:
                SpaceMembership.objects.create(membership=member, space=self.space, role="editor")
            client = APIClient()
            client.force_authenticate(user)
            self.clients.append(client)
            self.ids.append(user.pk)
        self.payload = {
            "survey_id": self.survey.pk, "subject": "Time off",
            "deadline": (timezone.now() + timedelta(days=2)).isoformat(),
            "stages": [
                {"title": "Parallel", "reviewers": self.ids[1:3], "quorum": 2},
                {"title": "Final", "reviewers": self.ids[3:4]},
            ],
        }

    def create_case(self):
        response = self.clients[0].post(CASES, self.payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.url = f"{CASES}{response.data['id']}/"
        return response.data

    def act(self, index, action, version, expected=200, **kwargs):
        response = self.clients[index].post(
            self.url, dict(action=action, version=version, **kwargs), format="json")
        self.assertEqual(response.status_code, expected, response.data)
        return response.data



class OperationsTest(OperationsFixture, TestCase):
    def test_quorum_serial_owner_and_stale_decisions(self):
        self.create_case()
        self.act(0, "approve", 1, 403)
        self.act(3, "approve", 1, 403)
        self.assertEqual(self.act(1, "approve", 1)["stage"], 0)
        self.act(1, "approve", 2, 403)
        self.act(2, "approve", 1, 409)
        self.assertEqual(self.act(2, "approve", 2)["stage"], 1)
        result = self.act(3, "approve", 3)
        self.assertEqual(result["status"], "approved")
        self.assertEqual(len(result["history"]), 4)
        self.assertEqual(result["history"][-1]["detail"]["notify"], [self.ids[0]])
        self.assertEqual(self.act(0, "close", 4)["status"], "closed")
        self.act(1, "note", 5, 409, note="late")

    def test_delegation_return_resubmit_reject(self):
        self.create_case()
        expiry = (timezone.now() + timedelta(days=1)).isoformat()
        self.act(1, "delegate", 1, 400, user_id=self.ids[0], expires=expiry)
        self.act(1, "delegate", 1, 400, user_id=self.ids[5], expires=expiry)
        self.act(1, "delegate", 1, user_id=self.ids[4], expires=expiry)
        self.act(1, "approve", 2, 403)
        self.act(4, "return", 2, note="please correct")
        self.assertEqual(self.clients[4].get(self.url).status_code, 404)
        self.act(0, "resubmit", 3, description="corrected")
        self.assertEqual(self.act(1, "reject", 4, note="invalid")["status"], "rejected")

    def test_delegation_expiry_and_quorum_one(self):
        self.payload["stages"][0]["quorum"] = 1
        self.create_case()
        self.act(1, "refer", 1, user_id=self.ids[4])
        case = OperationCase.objects.get()
        case.delegates[str(self.ids[1])]["expires"] = (timezone.now() - timedelta(days=1)).isoformat()
        case.save()
        self.assertEqual(self.clients[4].get(self.url).status_code, 404)
        self.assertEqual(self.act(1, "approve", 2)["stage"], 1)

    def test_public_tracking_is_redacted(self):
        data = self.create_case()
        self.act(1, "note", 1, note="private")
        response = APIClient().post(ROOT + "track/", {"tracking": data["tracking"]}, format="json")
        self.assertEqual(response.data, {"status": "processing"})
        self.assertEqual(self.clients[4].get(self.url).status_code, 404)
        self.assertEqual(self.clients[5].get(self.url).status_code, 404)
        self.assertEqual(self.clients[4].get(CASES).data["results"], [])
        feed = ROOT + "notifications/"
        self.assertEqual(self.clients[4].get(feed).data["results"], [])
        alerts = self.clients[1].get(feed).data["results"]
        self.assertEqual([alert["action"] for alert in alerts], ["created"])
        self.assertEqual(len(self.clients[1].get(CASES + "?assigned=1").data["results"]), 1)

    def test_attachments_recheck_grants(self):
        self.create_case()
        upload = self.url + "attachments/"
        response = self.clients[0].post(upload, {
            "file": SimpleUploadedFile("note.txt", b"proof"), "version": "1"})
        self.assertEqual(response.status_code, 201, response.data)
        path = f"{upload}{response.data['id']}/"
        self.assertEqual(self.clients[1].get(path).content, b"proof")
        self.assertEqual(self.clients[1].get(self.url + "export/").status_code, 200)
        SpaceMembership.objects.filter(membership__user_id=self.ids[1]).delete()
        self.assertEqual(self.clients[1].get(path).status_code, 404)
        self.assertEqual(self.clients[0].post(upload, {
            "file": SimpleUploadedFile("evil.txt", b"\xff"), "version": "2"}).status_code, 400)

    def test_submission_revision_and_replay(self):
        submission = Submission.objects.create(survey=self.survey, revision=12)
        self.payload["submission_id"] = submission.pk
        self.assertEqual(self.create_case()["revision"], 12)
        self.assertEqual(self.clients[0].post(CASES, self.payload, format="json").status_code, 409)
        self.assertEqual(OperationCase.objects.count(), 1)

    def test_invalid_reviewers_and_quorum(self):
        for reviewers in [[self.ids[0]], [self.ids[5]], self.ids[1:2] * 2, self.ids[1:2]]:
            self.payload["stages"][0]["reviewers"] = reviewers
            self.assertEqual(self.clients[0].post(CASES, self.payload, format="json").status_code, 400)


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class OperationRaceTest(OperationsFixture, TransactionTestCase):
    def test_one_winner_for_last_vote(self):
        self.payload["stages"] = [dict(self.payload["stages"][0], quorum=1)]
        self.create_case()
        barrier = Barrier(2)

        def vote(index):
            try:
                barrier.wait(timeout=10)
                return self.clients[index].post(
                    self.url, {"action": "approve", "version": 1}, format="json").status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(vote, [1, 2])), [200, 409])
        case = OperationCase.objects.get()
        self.assertEqual(case.status, "approved")
        self.assertEqual(case.history.filter(status="approved").count(), 1)
        self.assertEqual(case.history.last().detail["notify"], [self.ids[0]])
