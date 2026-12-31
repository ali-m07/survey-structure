from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    Answer, AuditEvent, Membership, Participant, Question, ResponseSession,
    RetentionRule, Section, Submission, Survey,
)
from .services.retention import purge_expired, validate_rule

API = "/api/v1/survey/"


@override_settings(ROOT_URLCONF="app.surveys.test_urlconf")
class RetentionRuleApiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("retention_admin")
        self.member = Membership.objects.create(user=self.admin, tenant_id="a", role="admin")
        self.editor = User.objects.create_user("retention_editor")
        Membership.objects.create(user=self.editor, tenant_id="a", role="editor")
        self.viewer = User.objects.create_user("retention_viewer")
        Membership.objects.create(user=self.viewer, tenant_id="a", role="viewer")
        self.admin_client = APIClient(); self.admin_client.force_authenticate(self.admin)
        self.editor_client = APIClient(); self.editor_client.force_authenticate(self.editor)
        self.viewer_client = APIClient(); self.viewer_client.force_authenticate(self.viewer)

    def test_put_creates_updates_and_audits(self):
        response = self.admin_client.put(API + "retention/", {
            "applies_to": ["submissions", "response_sessions"], "keep_days": 90,
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["applies_to"], ["response_sessions", "submissions"])
        rule = RetentionRule.objects.get(tenant_id="a")
        self.assertEqual(rule.keep_days, 90)
        self.assertEqual(rule.updated_by_id, str(self.admin.id))
        event = AuditEvent.objects.get(action="update.retention_rule", object_id=str(rule.pk))
        self.assertIsNone(event.detail["old"])
        # Updating the same row keeps one rule per tenant and records old/new.
        response = self.admin_client.put(API + "retention/", {
            "applies_to": ["audit_events"], "keep_days": 30,
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(RetentionRule.objects.filter(tenant_id="a").count(), 1)
        event = AuditEvent.objects.filter(action="update.retention_rule").latest("pk")
        self.assertEqual(event.detail["old"]["keep_days"], 90)
        self.assertEqual(event.detail["new"], {"applies_to": ["audit_events"], "keep_days": 30})

    def test_read_permissions(self):
        self.assertEqual(self.admin_client.get(API + "retention/").status_code, 200)
        self.assertEqual(self.editor_client.get(API + "retention/").status_code, 200)
        self.assertEqual(self.viewer_client.get(API + "retention/").status_code, 200)
        # Only manage_members may write.
        self.assertEqual(self.editor_client.put(API + "retention/", {
            "applies_to": ["submissions"], "keep_days": 30,
        }, format="json").status_code, 403)
        self.assertEqual(self.viewer_client.put(API + "retention/", {
            "applies_to": ["submissions"], "keep_days": 30,
        }, format="json").status_code, 403)

    def test_validation_rejects_unknown_duplicate_and_out_of_range(self):
        base = {"applies_to": ["submissions"]}
        cases = [
            {"applies_to": [], "keep_days": 30},
            {"applies_to": ["submissions", "submissions"], "keep_days": 30},
            {"applies_to": ["participants"], "keep_days": 30},
            {"applies_to": ["submissions"], "keep_days": 0},
            {"applies_to": ["submissions"], "keep_days": 3651},
            {"applies_to": ["submissions"], "keep_days": "30"},
            {"applies_to": ["submissions"], "keep_days": True},
            {"applies_to": "submissions", "keep_days": 30},
        ]
        for payload in cases:
            self.assertEqual(
                self.admin_client.put(API + "retention/", payload, format="json").status_code, 400,
                payload,
            )
        # The documented full kind list is accepted.
        response = self.admin_client.put(API + "retention/", {
            "applies_to": ["submissions", "answers", "response_sessions",
                           "audit_events", "delivery_events"],
            "keep_days": 365,
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)


@override_settings(ROOT_URLCONF="app.surveys.test_urlconf")
class PurgeTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.survey = Survey.objects.create(title="Retention", tenant_id="a")
        self.section = Section.objects.create(survey=self.survey, title="S")
        self.question = Question.objects.create(
            section=self.section, question_type="text", question_text="Q"
        )
        self.participant = Participant.objects.create(
            survey=self.survey, email="person@example.org", token="tok-retention"
        )
        # One old submission (with answer), one new. auto_now_add fields are
        # backdated explicitly after creation.
        self.old_submission = Submission.objects.create(
            survey=self.survey, participant=self.participant,
        )
        Submission.objects.filter(pk=self.old_submission.pk).update(submitted_at=self.now - timedelta(days=40))
        self.old_submission.refresh_from_db()
        Answer.objects.create(
            submission=self.old_submission, question=self.question,
            answer_text="old secret", answer_value={"v": "old"},
        )
        self.new_submission = Submission.objects.create(survey=self.survey)
        Answer.objects.create(
            submission=self.new_submission, question=self.question,
            answer_text="fresh answer", answer_value={"v": "fresh"},
        )
        self.old_session = ResponseSession.objects.create(
            survey=self.survey, response_id="11111111-1111-1111-1111-111111111111",
            resume_token="old-session", expires_at=self.now + timedelta(days=1),
        )
        ResponseSession.objects.filter(pk=self.old_session.pk).update(updated_at=self.now - timedelta(days=40))
        self.new_session = ResponseSession.objects.create(
            survey=self.survey, response_id="22222222-2222-2222-2222-222222222222",
            resume_token="new-session", expires_at=self.now + timedelta(days=1),
        )
        self.old_event = AuditEvent.objects.create(
            tenant_id="a", action="create.survey", object_id="1",
        )
        AuditEvent.objects.filter(pk=self.old_event.pk).update(created_at=self.now - timedelta(days=40))
        self.new_event = AuditEvent.objects.create(
            tenant_id="a", action="update.survey", object_id="1",
        )
        # A different tenant's data must never be touched.
        other_survey = Survey.objects.create(title="Other", tenant_id="b")
        self.other_submission = Submission.objects.create(survey=other_survey)
        Submission.objects.filter(pk=self.other_submission.pk).update(submitted_at=self.now - timedelta(days=400))

    def test_dry_run_returns_counts_without_deleting(self):
        RetentionRule.objects.create(
            tenant_id="a", applies_to=["submissions", "response_sessions", "audit_events"], keep_days=30,
        )
        counts = purge_expired(dry_run=True, now=self.now)
        self.assertEqual(counts, {"submissions": 1, "response_sessions": 1, "audit_events": 1})
        self.assertTrue(Submission.objects.filter(pk=self.old_submission.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.old_event.pk).exists())

    def test_purge_deletes_only_older_rows(self):
        RetentionRule.objects.create(
            tenant_id="a", applies_to=["submissions", "response_sessions", "audit_events"], keep_days=30,
        )
        counts = purge_expired(now=self.now)
        self.assertEqual(counts, {"submissions": 1, "response_sessions": 1, "audit_events": 1})
        self.assertFalse(Submission.objects.filter(pk=self.old_submission.pk).exists())
        self.assertFalse(Answer.objects.filter(submission=self.old_submission).exists())
        self.assertFalse(ResponseSession.objects.filter(pk=self.old_session.pk).exists())
        self.assertFalse(AuditEvent.objects.filter(pk=self.old_event.pk).exists())
        # Newer rows survive.
        self.assertTrue(Submission.objects.filter(pk=self.new_submission.pk).exists())
        self.assertTrue(ResponseSession.objects.filter(pk=self.new_session.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(pk=self.new_event.pk).exists())
        # Other tenants are untouched.
        self.assertTrue(Submission.objects.filter(pk=self.other_submission.pk).exists())
        # Participant identity is never deleted by retention rules.
        self.assertTrue(Participant.objects.filter(pk=self.participant.pk).exists())

    def test_answers_kind_anonymizes_without_deleting_submission(self):
        RetentionRule.objects.create(tenant_id="a", applies_to=["answers"], keep_days=30)
        counts = purge_expired(now=self.now)
        self.assertEqual(counts, {"answers": 1})
        self.assertTrue(Submission.objects.filter(pk=self.old_submission.pk).exists())
        answer = Answer.objects.get(submission=self.old_submission, question=self.question)
        self.assertEqual(answer.answer_text, "")
        self.assertEqual(answer.answer_value, {})
        fresh = Answer.objects.get(submission=self.new_submission)
        self.assertEqual(fresh.answer_text, "fresh answer")
        # A second run finds nothing left to anonymize.
        self.assertEqual(purge_expired(now=self.now), {})

    def test_submissions_kind_deletes_outright_skipping_anonymize(self):
        RetentionRule.objects.create(tenant_id="a", applies_to=["submissions", "answers"], keep_days=30)
        counts = purge_expired(now=self.now)
        self.assertEqual(counts, {"submissions": 1})
        self.assertFalse(Submission.objects.filter(pk=self.old_submission.pk).exists())

    def test_no_rule_means_no_changes(self):
        self.assertEqual(purge_expired(now=self.now), {})
        self.assertTrue(Submission.objects.filter(pk=self.old_submission.pk).exists())
