"""X-3: review-only response quality flags.

Heuristics run inside submit and only ever record open QualityFlag rows; no
flag deletes or mutates a submission by itself. Removal happens exclusively
through the audited resolve endpoint with removed_response.
"""
import uuid
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    Answer, AuditEvent, Membership, Question, QualityFlag, ResponseSession,
    Submission,
)
from .test_authoring import AuthoringFixture


class QualityFixture(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.survey.status = "active"
        self.survey.published_revision = self.survey.revision
        self.survey.settings = {"partial_responses": {"enabled": True}}
        self.survey.save()
        self.public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        self.sessions = self.public + "sessions/"
        self.flags_url = self.url + "quality-flags/"
        self.guest = APIClient()
        # Scalar questions for pattern detection (nps fixture question already exists).
        self.scale = Question.objects.create(
            section=self.section, question_type="scale", question_text="Speed?",
            options=["Slow", "Fast"],
        )
        self.rating = Question.objects.create(
            section=self.section, question_type="rating", question_text="Rate?",
        )
        self.text = Question.objects.create(
            section=self.section, question_type="text", question_text="Say?",
        )
        for offset, question in enumerate((self.score, self.scale, self.rating, self.text)):
            question.order = offset
            question.save(update_fields=["order"])

    def submit(self, answers, response_id=None, session=None):
        response_id = response_id or (str(session.response_id) if session else str(uuid.uuid4()))
        payload = {"response_id": response_id, "answers": answers}
        if session is not None:
            payload["resume_token"] = session.resume_token
        return self.guest.post(self.public + "submit/", payload, format="json"), response_id

    def start_session(self, response_id=None, created_at=None):
        response_id = response_id or str(uuid.uuid4())
        created = self.guest.post(
            self.sessions, {"response_id": response_id, "consent": True}, format="json"
        )
        self.assertEqual(created.status_code, 201, created.data)
        session = ResponseSession.objects.get(response_id=response_id)
        if created_at is not None:
            ResponseSession.objects.filter(pk=session.pk).update(created_at=created_at)
            session.refresh_from_db()
        return session

    def submit_via_session(self, answers, started_at=None):
        session = self.start_session(created_at=started_at)
        response, response_id = self.submit(answers, session=session)
        self.assertEqual(response.status_code, 201, response.data)
        return response, response_id

    def flags_of(self, flag_type):
        return QualityFlag.objects.filter(submission__survey=self.survey, flag_type=flag_type)


class QualityHeuristicTests(QualityFixture):
    def test_fast_submission_is_flagged_with_elapsed_and_answer_count(self):
        # 3 answers -> minimum 15s; a session started 2s ago is fast.
        answers = [
            {"question": self.score.pk, "value": 7},
            {"question": self.scale.pk, "value": "Fast"},
            {"question": self.text.pk, "value": "hi"},
        ]
        response, _ = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=2))
        self.assertEqual(self.flags_of("fast").count(), 1)
        flag = self.flags_of("fast").get()
        self.assertEqual(flag.status, "open")
        self.assertEqual(flag.score["answers"], 3)
        self.assertLess(flag.score["elapsed"], 15)
        self.assertIsNotNone(flag.score["elapsed"])

    def test_normal_paced_submission_is_not_flagged(self):
        answers = [
            {"question": self.score.pk, "value": 7},
            {"question": self.scale.pk, "value": "Fast"},
            {"question": self.rating.pk, "value": 4},
            {"question": self.text.pk, "value": "A considered answer"},
        ]
        # 4 answers -> minimum 20s; a 60s-old session passes.
        response, _ = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(self.flags_of("fast").count(), 0)

    def test_submit_without_session_is_never_flagged_fast(self):
        answers = [{"question": self.score.pk, "value": 7}]
        response, _ = self.submit(answers)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.flags_of("fast").count(), 0)

    def test_test_session_submissions_are_not_flagged(self):
        response_id = str(uuid.uuid4())
        created = self.guest.post(
            self.sessions,
            {"response_id": response_id, "consent": True, "is_test": True},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        session = ResponseSession.objects.get(response_id=response_id)
        answers = [
            {"question": self.score.pk, "value": 7},
            {"question": self.scale.pk, "value": "Fast"},
        ]
        response, _ = self.submit(answers, session=session)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(QualityFlag.objects.filter(submission__survey=self.survey).count(), 0)

    def test_straight_lining_scalars_are_flagged(self):
        answers = [
            {"question": self.score.pk, "value": 3},       # nps
            {"question": self.rating.pk, "value": 3},      # rating
        ] + [
            {"question": Question.objects.create(
                section=self.section, question_type="rating", question_text=f"R{i}",
                order=10 + i).pk, "value": 3}
            for i in range(3)
        ]
        # 5 scalar answers, all identical -> pattern.
        response, _ = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(self.flags_of("pattern").count(), 1)
        flag = self.flags_of("pattern").get()
        self.assertEqual(flag.score["total"], 5)
        self.assertEqual(flag.score["distribution"], {"3": 5})

    def test_varied_scalars_are_not_flagged(self):
        answers = [
            {"question": self.score.pk, "value": 3},
            {"question": self.rating.pk, "value": 4},
            {"question": Question.objects.create(
                section=self.section, question_type="scale", question_text="S1",
                options=["Low", "High"], order=10).pk, "value": "Low"},
        ]
        # Only 3 scalar values: below the 5-answer pattern threshold.
        response, _ = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(self.flags_of("pattern").count(), 0)

    def test_identical_answer_map_is_flagged_duplicate(self):
        answers = [
            {"question": self.score.pk, "value": 7},
            {"question": self.scale.pk, "value": "Fast"},
            {"question": self.rating.pk, "value": 4},
            {"question": self.text.pk, "value": "same words"},
            {"question": Question.objects.create(
                section=self.section, question_type="number", question_text="N",
                order=10).pk, "value": 12},
        ]
        first, first_id = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(self.flags_of("duplicate").count(), 0)
        second, second_id = self.submit_via_session(answers, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(second.status_code, 201, second.data)
        flag = self.flags_of("duplicate").get()
        self.assertEqual(flag.submission.response_id, uuid.UUID(second_id))
        self.assertGreaterEqual(flag.score["answers"], 5)

    def test_differing_answer_map_is_not_flagged_duplicate(self):
        base = [
            {"question": self.score.pk, "value": 7},
            {"question": self.scale.pk, "value": "Fast"},
            {"question": self.rating.pk, "value": 4},
            {"question": self.text.pk, "value": "same words"},
            {"question": Question.objects.create(
                section=self.section, question_type="number", question_text="N",
                order=10).pk, "value": 12},
        ]
        self.submit_via_session(base, started_at=timezone.now() - timedelta(seconds=60))
        varied = [dict(row) for row in base]
        varied[2]["value"] = 2
        response, _ = self.submit_via_session(varied, started_at=timezone.now() - timedelta(seconds=60))
        self.assertEqual(self.flags_of("duplicate").count(), 0)

    def test_flags_never_delete_or_alter_the_submission(self):
        answers = [
            {"question": self.score.pk, "value": 3},
            {"question": self.rating.pk, "value": 3},
        ] + [
            {"question": Question.objects.create(
                section=self.section, question_type="rating", question_text=f"R{i}",
                order=10 + i).pk, "value": 3}
            for i in range(3)
        ]
        response, response_id = self.submit_via_session(
            answers, started_at=timezone.now() - timedelta(seconds=1))
        submission = Submission.objects.get(response_id=response_id)
        self.assertTrue(Submission.objects.filter(pk=submission.pk).exists())
        self.assertEqual(Answer.objects.filter(submission=submission).count(), 5)
        submission.refresh_from_db()
        self.assertEqual(submission.survey_id, self.survey.pk)


class QualityFlagEndpointTests(QualityFixture):
    def setUp(self):
        super().setUp()
        self.submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        self.flag = QualityFlag.objects.create(
            submission=self.submission, flag_type="fast",
            reason="Too fast", score={"elapsed": 1.2, "answers": 3},
        )

    def test_listing_requires_view_responses(self):
        from .models import Space, SpaceMembership
        # Move the survey into a space so the read-only member can see it.
        space = Space.objects.create(tenant_id="a", name="Flags")
        self.survey.space = space
        self.survey.save(update_fields=["space"])
        viewer = User.objects.create_user("reader")
        membership = Membership.objects.create(user=viewer, tenant_id="a", role="viewer")
        SpaceMembership.objects.create(space=space, membership=membership, role="viewer")
        client = APIClient()
        client.force_authenticate(viewer)
        listed = client.get(self.flags_url)
        self.assertEqual(listed.status_code, 200, listed.data)
        self.assertEqual(listed.data["count"], 1)
        row = listed.data["results"][0]
        self.assertEqual(row["id"], self.flag.pk)
        self.assertEqual(row["flag_type"], "fast")
        self.assertEqual(row["response_id"], str(self.submission.response_id))
        self.assertEqual(row["status"], "open")
        self.assertIsNone(row["resolved_by"])

        # An org viewer override that revokes view_responses loses the list.
        self.survey.space = None
        self.survey.save(update_fields=["space"])
        self.member.permissions = {"view_responses": False}
        self.member.save()
        self.assertEqual(self.client.get(self.flags_url).status_code, 403)

    def test_listing_filters_by_status_and_rejects_bad_values(self):
        QualityFlag.objects.create(submission=self.submission, flag_type="pattern")
        dismissed = QualityFlag.objects.create(
            submission=self.submission, flag_type="duplicate", status="dismissed",
        )
        self.assertEqual(self.client.get(self.flags_url, {"status": "open"}).data["count"], 2)
        self.assertEqual(self.client.get(self.flags_url, {"status": "dismissed"}).data["count"], 1)
        self.assertEqual(self.client.get(self.flags_url, {"status": "all"}).data["count"], 3)
        self.assertEqual(self.client.get(self.flags_url, {"status": "bogus"}).status_code, 400)
        self.assertEqual(self.client.get(self.flags_url, {"page": 0}).status_code, 400)

    def test_listing_is_scoped_to_the_survey(self):
        # Build a second survey the member can also read.
        from .models import Section as SectionModel, Survey as SurveyModel
        second = SurveyModel.objects.create(title="Other", tenant_id="a", created_by_id=str(self.user.pk))
        SectionModel.objects.create(survey=second, title="S")
        other_submission = Submission.objects.create(survey=second, response_id=uuid.uuid4())
        QualityFlag.objects.create(submission=other_submission, flag_type="fast")
        listed = self.client.get(self.flags_url)
        self.assertEqual(listed.data["count"], 1)
        self.assertTrue(all(row["submission"] != other_submission.pk for row in listed.data["results"]))

    def test_resolve_confirms_and_dismisses_with_audit(self):
        confirmed = self.client.post(
            f"{self.flags_url}{self.flag.pk}/resolve/", {"status": "confirmed"}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        self.flag.refresh_from_db()
        self.assertEqual((self.flag.status, self.flag.resolved_by), ("confirmed", self.user))
        self.assertIsNotNone(self.flag.resolved_at)
        self.assertTrue(AuditEvent.objects.filter(action="resolve.quality_flag").exists())

        dismissed = self.client.post(
            f"{self.flags_url}{self.flag.pk}/resolve/",
            {"status": "dismissed", "note": "false positive"}, format="json")
        self.assertEqual(dismissed.status_code, 200, dismissed.data)
        self.flag.refresh_from_db()
        self.assertEqual(self.flag.status, "dismissed")
        self.assertIn("false positive", self.flag.reason)

        self.assertEqual(self.client.post(
            f"{self.flags_url}{self.flag.pk}/resolve/", {"status": "open"}, format="json").status_code, 400)

    def test_removed_response_requires_write_scope_and_deletes_only_then(self):
        from .models import Space, SpaceMembership
        removed = self.client.post(
            f"{self.flags_url}{self.flag.pk}/resolve/", {"status": "removed_response"}, format="json")
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertFalse(Submission.objects.filter(pk=self.submission.pk).exists())
        self.assertFalse(QualityFlag.objects.filter(pk=self.flag.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(action="remove.response").exists())

        # A read-only role (viewer) can see flags but cannot remove responses.
        space = Space.objects.create(tenant_id="a", name="ViewerFlags")
        self.survey.space = space
        self.survey.save(update_fields=["space"])
        viewer = User.objects.create_user("read_only")
        membership = Membership.objects.create(user=viewer, tenant_id="a", role="viewer")
        SpaceMembership.objects.create(space=space, membership=membership, role="viewer")
        client = APIClient()
        client.force_authenticate(viewer)
        submission = Submission.objects.create(survey=self.survey, response_id=uuid.uuid4())
        flag = QualityFlag.objects.create(submission=submission, flag_type="fast")
        self.assertEqual(client.get(self.flags_url).status_code, 200)
        blocked = client.post(
            f"{self.flags_url}{flag.pk}/resolve/", {"status": "removed_response"}, format="json")
        self.assertEqual(blocked.status_code, 403)
        self.assertTrue(Submission.objects.filter(pk=submission.pk).exists())
