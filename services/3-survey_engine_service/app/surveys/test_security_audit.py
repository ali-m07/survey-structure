"""X-14 security operations: file questions stay disabled and sensitive
operations write audit rows.

``FileQuestionRejectionTests`` walk every HTTP path that accepts question
objects (issue #19: ``file_upload``/``voice`` exist as model choices but
must stay unusable until a real storage/download lifecycle exists) and
assert a 400 before anything is persisted. The request-driven paths are
rejected by ``QuestionSerializer.validate`` / the question-bank validator /
``validate_proposal``; the stored-payload paths (templates, revision
snapshots) re-check the type against ``services.validation.SUPPORTED`` at
creation time (see ``apis/extras.py`` and ``SurveyViewSet._restore``).

``AuditCoverageTests`` assert the audit rows for the directive's sensitive
operations that had no test evidence; ``NegativeAuditTests`` prove denied
attempts write no audit rows. ``RetentionDeliveryEventTests`` pin the
``DeliveryEvent`` purge semantics: the model has no tenant column, so only
rows whose ``detail`` JSON carries the rule's ``tenant_id`` are purged.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, APIClient, force_authenticate

from .models import (
    AdminMFA, AuditEvent, DeliveryEvent, Membership, Question, QuestionBankItem,
    RetentionRule, Section, Space, SpaceMembership, Submission, Survey,
    SurveyRevision, SurveyTemplate, CompetencyFramework, CycleSubject,
    EvaluationCycle, ScoreRun,
)
from .services import mfa as mfa_service
from .services.audit_guard import DISABLED_QUESTION_TYPES
from .services.retention import purge_expired
from .services.validation import validate_structure
from .test_authoring import AuthoringFixture

API = "/api/v1/survey/"
FACTORY = APIRequestFactory()


def file_question(kind="file_upload", text="Upload your file?"):
    return {
        "question_text": text,
        "question_type": kind,
        "is_required": False,
        "options": [],
        "validation_rules": {},
    }


class FileQuestionRejectionTests(AuthoringFixture, TestCase):
    """Every creation path must reject file_upload/voice with a 400.

    The model keeps both choices (``Question.QUESTION_TYPE_CHOICES``), so the
    rejection has to happen at every path that accepts question objects —
    a path that silently accepts them would resurrect issue #19 without the
    storage, scanning and signed-download lifecycle it requires.
    """

    def assert_rejected(self, response):
        self.assertEqual(response.status_code, 400, getattr(response, "data", response.content))
        # Nothing was persisted and no bulk action was audited.
        self.assertEqual(list(self.section.questions.values_list("pk", flat=True)), [self.score.pk])
        self.assertFalse(AuditEvent.objects.exclude(action__in=("create.survey",)).exists())

    def test_serializer_rejects_file_upload_and_voice(self):
        from .apis.serializers import QuestionSerializer
        from rest_framework.request import Request
        for kind in DISABLED_QUESTION_TYPES:
            request = Request(FACTORY.post(API + "questions/", format="json"))
            request.user = self.user  # Request wrappers from the factory stay anonymous
            serializer = QuestionSerializer(
                data={"section": self.section.pk, "question_text": "Q?", "question_type": kind},
                context={"request": request},
            )
            self.assertFalse(serializer.is_valid(), kind)
            self.assertIn("File and voice uploads are not supported.", str(serializer.errors))

    def test_questions_post_rejects_file_upload_and_voice(self):
        for kind in DISABLED_QUESTION_TYPES:
            self.assert_rejected(self.client.post(API + "questions/", {
                "section": self.section.pk, "question_text": "Q?", "question_type": kind,
            }, format="json"))

    def test_questions_patch_rejects_file_upload_and_voice(self):
        question = Question.objects.create(
            section=self.section, question_type="text", question_text="Editable")
        for kind in DISABLED_QUESTION_TYPES:
            response = self.client.patch(
                f"{API}questions/{question.pk}/", {"question_type": kind}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
        question.refresh_from_db()
        self.assertEqual(question.question_type, "text")

    def test_bulk_questions_rejects_file_upload_and_voice(self):
        for kind in DISABLED_QUESTION_TYPES:
            self.assert_rejected(self.append(file_question(kind)))
        self.assertFalse(AuditEvent.objects.filter(action="bulk_questions.survey").exists())

    def test_insert_bank_questions_rejects_file_upload_and_voice(self):
        for kind in DISABLED_QUESTION_TYPES:
            self.assert_rejected(self.client.post(
                self.url + "insert-bank/", {"questions": [file_question(kind)]}, format="json"))

    def test_question_bank_create_rejects_file_upload_and_voice(self):
        for kind in DISABLED_QUESTION_TYPES:
            self.assert_rejected(self.client.post(API + "question-bank/", {
                "title": "Bad block", "questions": [file_question(kind)],
            }, format="json"))
        self.assertFalse(QuestionBankItem.objects.exists())

    def test_question_bank_patch_rejects_file_upload_and_voice(self):
        created = self.client.post(API + "question-bank/", {
            "title": "Good block", "questions": [file_question("rating")],
        }, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        for kind in DISABLED_QUESTION_TYPES:
            response = self.client.patch(
                f"{API}question-bank/{created.data['id']}/",
                {"questions": [file_question(kind)]}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
        created_item = QuestionBankItem.objects.get(pk=created.data["id"])
        self.assertEqual(created_item.questions[0]["question_type"], "rating")

    def test_apply_generated_rejects_file_upload_and_voice(self):
        for kind in DISABLED_QUESTION_TYPES:
            proposal = {"title": "T", "description": "", "sections": [
                {"title": "S", "questions": [file_question(kind)]}]}
            self.assert_rejected(self.client.post(
                self.url + "apply-generated/", proposal, format="json"))
            # The list form takes the same path through validate_proposal.
            self.assert_rejected(self.client.post(
                self.url + "apply-generated/", [file_question(kind)], format="json"))

    def test_use_template_rejects_stored_file_upload_question(self):
        """Templates are stored structures; a legacy/foreign structure with a
        disabled type must not materialize live questions."""
        template = SurveyTemplate.objects.create(
            tenant_id="a", name="Legacy",
            structure={"id": self.survey.pk, "title": "Legacy", "description": "",
                       "settings": {}, "sections": [
                           {"title": "S", "order": 0, "questions": [
                               {"id": 1, "question_text": "Upload?", "question_type": "file_upload",
                                "is_required": False, "order": 0, "options": [], "validation_rules": {}}]}]},
        )
        response = self.client.post(API + f"templates/{template.pk}/use/", {"title": "Copy"}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Question.objects.exclude(pk=self.score.pk).exists())

    def test_restore_rejects_stored_file_upload_question(self):
        """Revision snapshots are stored structures; the same guard applies."""
        SurveyRevision.objects.create(
            survey=self.survey, number=3,
            snapshot={"title": "Snap", "description": "", "settings": {}, "translations": {},
                      "sections": [
                          {"title": "S", "description": "", "order": 0, "translations": {},
                           "questions": [
                               {"id": 1, "question_text": "Upload?", "question_html": "",
                                "question_type": "voice", "is_required": False, "order": 0,
                                "options": [], "option_ids": [], "option_translations": {},
                                "validation_rules": {}, "translations": {}}]}]},
            created_by_id=str(self.user.pk),
        )
        response = self.client.post(self.url + "revisions/3/restore/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        # The rollback left no half-restored survey behind.
        self.assertFalse(Question.objects.exclude(pk=self.score.pk).exists())

    def test_validate_structure_rejects_orm_file_upload_rows(self):
        """Safety net: even a row that sneaks past creation cannot publish."""
        Question.objects.create(
            section=self.section, question_type="file_upload", question_text="Sneaked")
        from rest_framework.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            validate_structure(self.survey)


class ReportReleaseAuditTests(TestCase):
    """evaluation.report.release / revoke had no audit assertions."""

    def setUp(self):
        self.admin = User.objects.create_user("release_admin")
        Membership.objects.create(user=self.admin, tenant_id="org", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        framework = CompetencyFramework.objects.create(tenant_id="org", name="F")
        self.cycle = EvaluationCycle.objects.create(tenant_id="org", framework=framework, status="review")
        self.subject = CycleSubject.objects.create(cycle=self.cycle, name="E", email="e@example.org")
        ScoreRun.objects.create(cycle=self.cycle, version=1, results={})
        self.base = f"{API}evaluation/cycles/{self.cycle.pk}/"

    def test_release_and_revoke_are_audited(self):
        self.assertEqual(self.client.post(
            self.base + "approve/", {"version": 1}, format="json").status_code, 200)
        released = self.client.post(
            f"{self.base}subjects/{self.subject.pk}/release/", {}, format="json")
        self.assertEqual(released.status_code, 201, released.data)
        event = AuditEvent.objects.get(action="evaluation.report.release")
        self.assertEqual(event.object_id, str(released.data["id"]))
        self.assertEqual(event.tenant_id, "org")
        self.assertEqual(event.user, self.admin)
        self.assertEqual(event.detail["cycle_id"], self.cycle.pk)
        revoked = self.client.post(
            f"{self.base}subjects/{self.subject.pk}/revoke/", {}, format="json")
        self.assertEqual(revoked.status_code, 200, revoked.data)
        event = AuditEvent.objects.get(action="evaluation.report.revoke")
        self.assertEqual(event.object_id, str(self.subject.pk))
        self.assertEqual(event.detail["revoked"], 1)


class SharedReportAuditTests(AuthoringFixture, TestCase):
    """create.report_share / revoke.report_share had no audit assertions."""

    def seed_responses(self):
        for index in range(5):
            submission = Submission.objects.create(survey=self.survey)
            Answer = self.score.answers.model
            Answer.objects.create(submission=submission, question=self.score, answer_value=index + 1)

    def test_create_and_revoke_are_audited(self):
        self.seed_responses()
        now = timezone.now()
        window = {"release_at": now.isoformat(),
                  "expires_at": (now + timedelta(days=1)).isoformat()}
        created = self.client.post(self.url + "report-shares/", window, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        event = AuditEvent.objects.get(action="create.report_share")
        self.assertEqual(event.object_id, str(created.data["id"]))
        self.assertEqual(event.tenant_id, "a")
        self.assertEqual(event.user, self.user)
        self.assertEqual(self.client.delete(
            self.url + f"report-shares/{created.data['id']}/").status_code, 204)
        event = AuditEvent.objects.get(action="revoke.report_share")
        self.assertEqual(event.object_id, str(created.data["id"]))
        # Deleting again is a no-op and writes no second audit row.
        self.assertEqual(self.client.delete(
            self.url + f"report-shares/{created.data['id']}/").status_code, 204)
        self.assertEqual(AuditEvent.objects.filter(action="revoke.report_share").count(), 1)


class MfaRemoveAuditTests(TestCase):
    """mfa.enroll/confirm already had assertions; mfa.remove did not."""

    def setUp(self):
        self.user = User.objects.create_user("mfa_remove_user", password="pass-123456")
        Membership.objects.create(user=self.user, tenant_id="a", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def code_for(self, mfa, step_offset=0):
        from datetime import datetime, timezone as tz
        current = mfa_service._counter(datetime.now(tz.utc))
        return mfa_service.totp_code(
            mfa_service.open_secret(mfa.secret), mfa_service.step_start(current + step_offset))

    def test_remove_is_audited(self):
        enrolled = self.client.post(API + "auth/mfa/enroll/", {}, format="json")
        self.assertEqual(enrolled.status_code, 200, enrolled.data)
        mfa = AdminMFA.objects.get(user=self.user)
        confirmed = self.client.post(
            API + "auth/mfa/confirm/", {"code": self.code_for(mfa)}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        removed = self.client.delete(
            API + "auth/mfa/", data={"code": self.code_for(mfa, 1)}, format="json")
        self.assertEqual(removed.status_code, 204, removed.data)
        event = AuditEvent.objects.get(action="mfa.remove")
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.detail["model"], "adminmfa")


class PolicyAndRoleAuditTests(TestCase):
    """AI policy, org membership and space membership role changes."""

    def setUp(self):
        self.admin = User.objects.create_user("role_admin")
        from django.utils import timezone
        from .models import AdminMFA
        AdminMFA.objects.create(user=self.admin, confirmed_at=timezone.now())
        Membership.objects.create(user=self.admin, tenant_id="a", role="admin")
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.target = User.objects.create_user("role_target")
        self.target_member = Membership.objects.create(user=self.target, tenant_id="a", role="editor")

    def test_ai_policy_update_is_audited(self):
        response = self.client.patch(API + "ai-policy/",
                                    {"enabled": True, "daily_calls": 10}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        event = AuditEvent.objects.get(action="ai.policy.update")
        self.assertEqual(event.tenant_id, "a")
        self.assertEqual(event.detail, {"enabled": True, "daily_calls": 10})

    def test_membership_assign_and_remove_are_audited(self):
        assigned = self.client.post(API + "members/",
                                    {"username": "role_target", "role": "viewer"}, format="json")
        self.assertEqual(assigned.status_code, 201, assigned.data)
        event = AuditEvent.objects.get(action="assign.membership.viewer")
        self.assertEqual(event.object_id, str(self.target_member.pk))
        removed = self.client.delete(f"{API}members/{self.target_member.pk}/")
        self.assertEqual(removed.status_code, 204)
        event = AuditEvent.objects.get(action="remove.membership")
        self.assertEqual(event.object_id, str(self.target_member.pk))

    def test_space_member_assign_and_remove_are_audited(self):
        space = Space.objects.create(name="Audited", tenant_id="a")
        admin_member = Membership.objects.get(user=self.admin, tenant_id="a")
        SpaceMembership.objects.create(space=space, membership=admin_member, role="admin")
        assigned = self.client.post(f"{API}spaces/{space.pk}/members/",
                                    {"username": "role_target", "role": "viewer"}, format="json")
        self.assertEqual(assigned.status_code, 200, assigned.data)
        event = AuditEvent.objects.get(action="assign.space_member")
        self.assertEqual(event.object_id, str(space.pk))
        self.assertEqual(event.detail["role"], "viewer")
        removed = self.client.post(f"{API}spaces/{space.pk}/members/remove/",
                                   {"username": "role_target"}, format="json")
        self.assertEqual(removed.status_code, 200, removed.data)
        event = AuditEvent.objects.get(action="remove.space_member")
        self.assertEqual(event.detail["user_id"], self.target_member.user_id)


class DataExportAuditTests(AuthoringFixture, TestCase):
    """The three data exports had no audit rows (export.participants did)."""

    def test_exports_are_audited(self):
        for action, suffix in (("export.data", "export/"),
                               ("export.metrics", "metrics/export/"),
                               ("export.responses", "responses/export/")):
            with self.subTest(action=action):
                response = self.client.get(self.url + suffix)
                self.assertEqual(response.status_code, 200, response.content[:200])
                event = AuditEvent.objects.get(action=action)
                self.assertEqual(event.object_id, str(self.survey.pk))
                self.assertEqual(event.detail["survey_id"], self.survey.pk)
                self.assertEqual(event.user, self.user)


class NegativeAuditTests(AuthoringFixture, TestCase):
    """Denied attempts must not write audit rows with sensitive detail."""

    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user("neg_viewer")
        Membership.objects.create(user=self.viewer, tenant_id="a", role="viewer")
        self.viewer_client = APIClient()
        self.viewer_client.force_authenticate(self.viewer)
        self.outsider = User.objects.create_user("neg_outsider")
        Membership.objects.create(user=self.outsider, tenant_id="b", role="admin")
        self.outsider_client = APIClient()
        self.outsider_client.force_authenticate(self.outsider)

    def test_viewer_retention_write_is_denied_without_audit(self):
        response = self.viewer_client.put(API + "retention/", {
            "applies_to": ["submissions"], "keep_days": 30}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuditEvent.objects.filter(action="update.retention_rule").exists())

    def test_viewer_member_permission_change_is_denied_without_audit(self):
        target = User.objects.create_user("neg_target")
        member = Membership.objects.create(user=target, tenant_id="a", role="editor")
        response = self.viewer_client.post(
            f"{API}members/{member.pk}/permissions/", {"permissions": {}}, format="json")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            AuditEvent.objects.filter(action="update.membership_permissions").exists())

    def test_viewer_participant_export_is_denied_without_audit(self):
        response = self.viewer_client.get(self.url + "participants/export/")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuditEvent.objects.filter(action="export.participants").exists())

    def test_outsider_data_export_is_denied_without_audit(self):
        for suffix in ("export/", "metrics/export/", "responses/export/"):
            with self.subTest(suffix=suffix):
                response = self.outsider_client.get(self.url + suffix)
                self.assertEqual(response.status_code, 404)
        self.assertFalse(AuditEvent.objects.filter(
            action__in=("export.data", "export.metrics", "export.responses")).exists())

    def test_anonymous_pdf_download_is_denied_without_audit(self):
        framework = CompetencyFramework.objects.create(tenant_id="a", name="Neg")
        cycle = EvaluationCycle.objects.create(tenant_id="a", framework=framework)
        subject = CycleSubject.objects.create(cycle=cycle, name="S", email="s@example.org")
        anon = APIClient()
        response = anon.get(f"{API}evaluation/reports/{subject.pk}/pdf/")
        self.assertIn(response.status_code, (401, 403))
        self.assertFalse(AuditEvent.objects.filter(action="download.report_pdf").exists())


class RetentionDeliveryEventTests(TestCase):
    """DeliveryEvent purge semantics: no tenant column, detail-based scoping."""

    def setUp(self):
        self.now = timezone.now()
        RetentionRule.objects.create(
            tenant_id="a", applies_to=["delivery_events"], keep_days=30)

    def seed(self, external_id, detail, days):
        event = DeliveryEvent.objects.create(
            channel="email", external_id=external_id, kind="sent", detail=detail)
        DeliveryEvent.objects.filter(pk=event.pk).update(
            created_at=self.now - timedelta(days=days))
        return event

    def test_only_rows_with_the_rules_tenant_id_are_purged(self):
        own_old = self.seed("own-old", {"tenant_id": "a"}, 40)
        foreign_old = self.seed("foreign-old", {"tenant_id": "b"}, 40)
        untagged_old = self.seed("untagged-old", {}, 40)
        own_new = self.seed("own-new", {"tenant_id": "a"}, 5)
        # Dry run counts without deleting.
        self.assertEqual(purge_expired(dry_run=True, now=self.now), {"delivery_events": 1})
        self.assertEqual(DeliveryEvent.objects.count(), 4)
        counts = purge_expired(now=self.now)
        self.assertEqual(counts, {"delivery_events": 1})
        self.assertFalse(DeliveryEvent.objects.filter(pk=own_old.pk).exists())
        # Rows without the rule's tenant_id — including untagged rows — survive.
        self.assertTrue(DeliveryEvent.objects.filter(pk=foreign_old.pk).exists())
        self.assertTrue(DeliveryEvent.objects.filter(pk=untagged_old.pk).exists())
        self.assertTrue(DeliveryEvent.objects.filter(pk=own_new.pk).exists())
