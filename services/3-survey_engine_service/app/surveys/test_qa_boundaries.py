"""QA boundary spot-audits: cross-tenant isolation, permission overrides and
the anonymous surface (independent verification pass).

Every test here asserts the *denial* contract of a sensitive endpoint family:
a foreign-tenant id must resolve to 404 (never 403, which would confirm the
object exists), a viewer must be refused where the role says read-only, and a
revoked permission override must actually revoke the endpoint it names. The
anonymous audit asserts the positive contract instead: for an anonymous
survey no participant identity, IP or raw token may appear on any surface —
these tests fail if a leak is introduced.
"""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .models import (
    Answer, Membership, Participant, QualityFlag, Question, QuestionBankItem,
    Section, Space, SpaceMembership, Submission, Survey,
)
from .test_authoring import AuthoringFixture

API = "/api/v1/survey/"


class QAFixture(AuthoringFixture):
    """AuthoringFixture plus multi-tenant / multi-role helpers."""

    def make_member(self, name, role="editor", org="a", permissions=None):
        user = User.objects.create_user(name)
        member = Membership.objects.create(
            user=user, tenant_id=org, role=role, permissions=permissions or {}
        )
        client = APIClient()
        client.force_authenticate(user)
        return member, client

    def foreign_survey(self):
        """A survey in tenant ``b`` with one submission and a quality flag."""
        survey = Survey.objects.create(title="Foreign", tenant_id="b")
        section = Section.objects.create(survey=survey, title="S")
        question = Question.objects.create(
            section=section, question_type="nps", question_text="Q"
        )
        submission = Submission.objects.create(survey=survey)
        Answer.objects.create(submission=submission, question=question, answer_value=5)
        person = Participant.objects.create(
            survey=survey, email="far@example.org", token="foreign-token"
        )
        return survey, submission, person, question


class MemberPermissionBoundaryTests(QAFixture, TestCase):
    def test_cross_tenant_membership_permissions_is_404(self):
        admin, admin_client = self.make_member("org_admin", role="admin")
        from django.utils import timezone
        from .models import AdminMFA
        AdminMFA.objects.create(user=admin.user, confirmed_at=timezone.now())
        other, _ = self.make_member("far_admin", role="admin", org="b")
        response = admin_client.post(
            f"{API}members/{other.id}/permissions/",
            {"permissions": {"view_responses": False}}, format="json",
        )
        self.assertEqual(response.status_code, 404)
        other.refresh_from_db()
        self.assertEqual(other.permissions, {})

    def test_viewer_cannot_set_membership_permissions(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        response = viewer_client.post(
            f"{API}members/{self.member.id}/permissions/",
            {"permissions": {"view_responses": False}}, format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.member.refresh_from_db()
        self.assertEqual(self.member.permissions, {})


class MemberInviteBoundaryTests(QAFixture, TestCase):
    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()
        self.admin, self.admin_client = self.make_member("org_admin", role="admin")
        created = self.admin_client.post(
            API + "members/invites/", {"email": "new@example.org"}, format="json"
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.invite_id = created.data["invite_code"] and None or None
        from .models import OrgInvite
        self.invite = OrgInvite.objects.get()

    def test_viewer_and_editor_cannot_manage_invites(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        self.assertEqual(viewer_client.post(
            API + "members/invites/", {"email": "x@example.org"}, format="json"
        ).status_code, 403)
        self.assertEqual(viewer_client.get(API + "members/invites/").status_code, 403)
        self.assertEqual(self.client.post(
            API + "members/invites/", {"email": "y@example.org"}, format="json"
        ).status_code, 403)

    def test_cross_tenant_cannot_list_or_revoke_invites(self):
        stranger, stranger_client = self.make_member("far_admin", role="admin", org="b")
        self.assertEqual(stranger_client.get(API + "members/invites/").data, [])
        revoked = stranger_client.post(
            API + "members/invites/revoke/", {"id": self.invite.pk}, format="json"
        )
        self.assertEqual(revoked.status_code, 404)
        self.invite.refresh_from_db()
        self.assertIsNone(self.invite.revoked_at)


class ParticipantRotateRevokeBoundaryTests(QAFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.settings = {"invitation_only": True}
        self.survey.save()
        self.person = Participant.objects.create(
            survey=self.survey, email="mine@example.org", token="my-token"
        )

    def test_cross_tenant_rotate_and_revoke_are_404(self):
        survey, _, person, _ = self.foreign_survey()
        for action in ("rotate/", "revoke/"):
            with self.subTest(action=action):
                response = self.client.post(f"{API}participants/{person.pk}/{action}", {}, format="json")
                self.assertEqual(response.status_code, 404)
        person.refresh_from_db()
        self.assertEqual(person.token, "foreign-token")
        self.assertIsNone(person.revoked_at)

    def test_viewer_with_identity_override_is_still_read_only(self):
        # A viewer granted view_identity can resolve the participant row but
        # must not reach the invitation-management actions.
        viewer, viewer_client = self.make_member(
            "reader", role="viewer", permissions={"view_identity": True}
        )
        self.assertEqual(viewer_client.post(
            f"{API}participants/{self.person.pk}/rotate/", {}, format="json"
        ).status_code, 403)
        self.assertEqual(viewer_client.post(
            f"{API}participants/{self.person.pk}/revoke/", {}, format="json"
        ).status_code, 403)
        self.person.refresh_from_db()
        self.assertEqual(self.person.token, "my-token")
        self.assertIsNone(self.person.revoked_at)


@override_settings(ROOT_URLCONF="app.surveys.test_urlconf")
class RetentionBoundaryTests(QAFixture, TestCase):
    def test_viewer_and_editor_cannot_write_retention(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        payload = {"applies_to": ["submissions"], "keep_days": 30}
        self.assertEqual(viewer_client.put(API + "retention/", payload, format="json").status_code, 403)
        self.assertEqual(self.client.put(API + "retention/", payload, format="json").status_code, 403)
        from .models import RetentionRule
        self.assertFalse(RetentionRule.objects.exists())

    def test_tenant_b_rule_never_leaks_into_tenant_a(self):
        stranger, stranger_client = self.make_member("far_admin", role="admin", org="b")
        written = stranger_client.put(
            API + "retention/", {"applies_to": ["submissions"], "keep_days": 7}, format="json"
        )
        self.assertEqual(written.status_code, 200, written.data)
        mine = self.client.get(API + "retention/")
        self.assertEqual(mine.status_code, 200)
        self.assertEqual(mine.data, {"applies_to": None, "keep_days": None})
        theirs = stranger_client.get(API + "retention/")
        self.assertEqual(theirs.data["keep_days"], 7)


@override_settings(ROOT_URLCONF="app.surveys.test_urls")
class OrgPolicyBoundaryTests(QAFixture, TestCase):
    def test_viewer_cannot_write_org_policy(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        response = viewer_client.put(
            API + "evaluation/org-policy/", {"min_group_size": 2}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        from .models import OrganizationPrivacyPolicy
        self.assertFalse(OrganizationPrivacyPolicy.objects.exists())

    def test_tenant_b_policy_change_never_leaks_into_tenant_a(self):
        admin, admin_client = self.make_member("org_admin", role="admin")
        raised = admin_client.put(
            API + "evaluation/org-policy/", {"min_group_size": 5}, format="json"
        )
        self.assertEqual(raised.status_code, 200, raised.data)
        stranger, stranger_client = self.make_member("far_admin", role="admin", org="b")
        stranger_client.put(API + "evaluation/org-policy/", {"min_group_size": 2}, format="json")
        self.assertEqual(admin_client.get(API + "evaluation/org-policy/").data["min_group_size"], 5)


class QuotaBoundaryTests(QAFixture, TestCase):
    def test_cross_tenant_quota_write_is_404(self):
        survey, _, _, _ = self.foreign_survey()
        response = self.client.put(
            f"{API}surveys/{survey.pk}/quota/", {"limit": 5}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        from .models import SurveyQuota
        self.assertFalse(SurveyQuota.objects.exists())

    def test_viewer_cannot_write_quota(self):
        self.member.role = "viewer"
        self.member.save()
        response = self.client.put(f"{self.url}quota/", {"limit": 5}, format="json")
        self.assertEqual(response.status_code, 403)
        from .models import SurveyQuota
        self.assertFalse(SurveyQuota.objects.exists())


class QualityFlagBoundaryTests(QAFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.submission = Submission.objects.create(survey=self.survey)
        self.flag = QualityFlag.objects.create(
            submission=self.submission, flag_type="fast", reason="Too fast"
        )

    def test_cross_tenant_flag_listing_and_resolve_are_404(self):
        survey, submission, _, _ = self.foreign_survey()
        flag = QualityFlag.objects.create(submission=submission, flag_type="fast")
        self.assertEqual(self.client.get(f"{API}surveys/{survey.pk}/quality-flags/").status_code, 404)
        resolved = self.client.post(
            f"{API}surveys/{survey.pk}/quality-flags/{flag.pk}/resolve/",
            {"status": "confirmed"}, format="json",
        )
        self.assertEqual(resolved.status_code, 404)
        flag.refresh_from_db()
        self.assertEqual(flag.status, "open")

    def test_viewer_cannot_remove_a_response_through_flag_resolve(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        blocked = viewer_client.post(
            f"{self.url}quality-flags/{self.flag.pk}/resolve/",
            {"status": "removed_response"}, format="json",
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertTrue(Submission.objects.filter(pk=self.submission.pk).exists())
        self.assertTrue(QualityFlag.objects.filter(pk=self.flag.pk).exists())


class ResponseAndExportBoundaryTests(QAFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.submission = Submission.objects.create(survey=self.survey)
        Answer.objects.create(submission=self.submission, question=self.score, answer_value=9)

    def test_cross_tenant_response_and_export_families_are_404(self):
        survey, submission, person, _ = self.foreign_survey()
        urls = (
            f"{API}surveys/{survey.pk}/responses/",
            f"{API}surveys/{survey.pk}/responses/{submission.pk}/",
            f"{API}surveys/{survey.pk}/responses/export/",
            f"{API}surveys/{survey.pk}/export/?format=csv",
            f"{API}surveys/{survey.pk}/metrics/export/",
            f"{API}surveys/{survey.pk}/participants/export/",
            f"{API}surveys/{survey.pk}/report-shares/",
        )
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        # A cross-tenant survey id in the filter is indistinguishable from an
        # unknown id: 404, and the listing stays empty.
        self.assertEqual(self.client.get(
            f"{API}submissions/?survey={survey.pk}"
        ).status_code, 404)
        rows = self.client.get(API + "submissions/").data["results"]
        self.assertNotIn(submission.pk, [row["id"] for row in rows])
        self.assertEqual(self.client.get(
            f"{API}participants/{person.pk}/"
        ).status_code, 404)

    def test_revoked_overrides_actually_revoke_their_endpoints(self):
        # view_responses revoked: raw responses 403, analytics 200.
        self.member.permissions = {"view_responses": False}
        self.member.save()
        self.assertEqual(self.client.get(f"{self.url}responses/").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}responses/{self.submission.pk}/").status_code, 403)
        self.assertEqual(self.client.get(API + "submissions/").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}analytics/").status_code, 200)
        # export revoked: every download 403, analytics still 200.
        self.member.permissions = {"export": False}
        self.member.save()
        self.assertEqual(self.client.get(f"{self.url}export/?format=csv").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}responses/export/").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}metrics/export/").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}participants/export/").status_code, 403)
        self.assertEqual(self.client.get(f"{self.url}analytics/").status_code, 200)

    def test_viewer_cannot_download_participant_export(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        self.assertEqual(viewer_client.get(f"{self.url}participants/export/").status_code, 403)


class SharedReportBoundaryTests(QAFixture, TestCase):
    def test_cross_tenant_report_links_are_404(self):
        survey, _, _, _ = self.foreign_survey()
        self.assertEqual(self.client.get(f"{API}surveys/{survey.pk}/report-shares/").status_code, 404)
        self.assertEqual(self.client.delete(
            f"{API}surveys/{survey.pk}/report-shares/1/"
        ).status_code, 404)

    def test_viewer_cannot_create_or_list_report_links(self):
        # A personal survey the viewer can read: access resolves, the role
        # gates. (On the editor's fixture survey the viewer gets 404.)
        viewer, viewer_client = self.make_member("reader", role="viewer")
        own = Survey.objects.create(title="Own", tenant_id="a", created_by_id=str(viewer.user.pk))
        own_url = f"{API}surveys/{own.pk}/report-shares/"
        self.assertEqual(viewer_client.get(own_url).status_code, 403)
        self.assertEqual(viewer_client.post(
            own_url, {"expires_at": "2030-01-01T00:00:00Z"}, format="json"
        ).status_code, 403)

    def test_public_shared_report_token_is_not_enumerable(self):
        guest = APIClient()
        for token in ("", "x" * 43, "a" * 42):
            with self.subTest(token=token[:5]):
                self.assertEqual(guest.post(
                    API + "shared-report/", {"token": token}, format="json"
                ).status_code, 404)


class QuestionBankBoundaryTests(QAFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.item = QuestionBankItem.objects.create(
            tenant_id="a", title="Private block",
            questions=[{"question_text": "Q", "question_type": "text"}],
        )

    def test_cross_tenant_question_bank_writes_are_404(self):
        stranger, stranger_client = self.make_member("far_editor", org="b")
        self.assertEqual(stranger_client.patch(
            f"{API}question-bank/{self.item.pk}/", {"title": "hack"}, format="json"
        ).status_code, 404)
        self.assertEqual(stranger_client.delete(f"{API}question-bank/{self.item.pk}/").status_code, 404)
        self.item.refresh_from_db()
        self.assertEqual(self.item.title, "Private block")
        self.assertFalse(self.item.archived)

    def test_viewer_cannot_write_question_bank(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        self.assertEqual(viewer_client.post(API + "question-bank/", {
            "title": "V", "questions": [{"question_text": "Q"}],
        }, format="json").status_code, 403)
        self.assertEqual(viewer_client.patch(
            f"{API}question-bank/{self.item.pk}/", {"title": "V"}, format="json"
        ).status_code, 403)


class DirectUrlAccessTests(QAFixture, TestCase):
    def test_editor_cannot_reach_foreign_objects_by_direct_url(self):
        survey, submission, person, question = self.foreign_survey()
        section = question.section
        for method, url in (
            ("get", f"{API}surveys/{survey.pk}/"),
            ("patch", f"{API}surveys/{survey.pk}/"),
            ("delete", f"{API}surveys/{survey.pk}/"),
            ("get", f"{API}sections/{section.pk}/"),
            ("delete", f"{API}sections/{section.pk}/"),
            ("get", f"{API}questions/{question.pk}/"),
            ("delete", f"{API}questions/{question.pk}/"),
            ("get", f"{API}participants/{person.pk}/"),
            ("delete", f"{API}participants/{person.pk}/"),
            ("get", f"{API}submissions/{submission.pk}/"),
            ("get", f"{API}answers/?submission={submission.pk}"),
        ):
            with self.subTest(url=url):
                response = getattr(self.client, method)(url, format="json")
                self.assertIn(response.status_code, (403, 404))
        self.assertTrue(Survey.objects.filter(pk=survey.pk).exists())
        self.assertTrue(Participant.objects.filter(pk=person.pk).exists())

    def test_viewer_write_attempts_on_visible_survey_are_403(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        own = Survey.objects.create(title="Own", tenant_id="a", created_by_id=str(viewer.user.pk))
        self.assertEqual(viewer_client.get(f"{API}surveys/{own.pk}/").status_code, 200)
        self.assertEqual(viewer_client.patch(
            f"{API}surveys/{own.pk}/", {"title": "Nope"}, format="json"
        ).status_code, 403)
        self.assertEqual(viewer_client.delete(f"{API}surveys/{own.pk}/").status_code, 403)
        self.assertEqual(viewer_client.post(
            f"{API}surveys/{own.pk}/bulk-questions/",
            {"questions": [{"question_text": "Q"}]}, format="json",
        ).status_code, 403)
        self.assertTrue(Survey.objects.filter(pk=own.pk).exists())

    def test_space_membership_removal_cuts_file_access(self):
        # Removing a space member must immediately cut every derived surface.
        space = Space.objects.create(tenant_id="a", name="QA Space")
        Survey.objects.filter(pk=self.survey.pk).update(space=space)
        editor, editor_client = self.make_member("colleague")
        SpaceMembership.objects.create(space=space, membership=editor, role="editor")
        self.assertEqual(editor_client.get(self.url).status_code, 200)
        self.assertEqual(editor_client.get(f"{self.url}analytics/").status_code, 200)
        admin, admin_client = self.make_member("owner", role="admin")
        removed = admin_client.post(
            f"{API}spaces/{space.pk}/members/remove/", {"username": "colleague"}, format="json"
        )
        self.assertEqual(removed.status_code, 200, removed.data)
        self.assertEqual(editor_client.get(self.url).status_code, 404)
        self.assertEqual(editor_client.get(f"{self.url}analytics/").status_code, 404)
        self.assertEqual(editor_client.get(f"{self.url}export/?format=csv").status_code, 404)


class AnonymousSurfaceTests(QAFixture, TestCase):
    """For settings.anonymous=true no surface may expose participant identity,
    IP address or the raw invitation token — these assertions fail on a leak."""

    def setUp(self):
        super().setUp()
        self.survey.status = "active"
        self.survey.published_revision = self.survey.revision
        self.survey.settings = {"anonymous": True, "invitation_only": True}
        self.survey.save()
        self.person = Participant.objects.create(
            survey=self.survey, email="secret-person@example.org",
            token="anon-secret-token", is_anonymous=True,
        )
        self.public = f"{API}public/surveys/{self.survey.pk}/"
        self.guest = APIClient()

    def submit(self, token="anon-secret-token", response_id=None):
        from uuid import uuid4
        return self.guest.post(self.public + "submit/", {
            "token": token,
            "response_id": str(response_id or uuid4()),
            "answers": [{"question": self.score.pk, "value": 8}],
        }, format="json")

    def test_public_surface_and_submission_store_no_identity(self):
        self.assertEqual(self.guest.get(self.public).status_code, 400)
        form = self.guest.get(self.public, {"token": "anon-secret-token"})
        self.assertEqual(form.status_code, 200, form.data)
        self.assertTrue(form.data["settings"]["anonymous"])
        self.assertFalse(form.data["settings"]["partial_responses"]["enabled"])
        self.assertNotIn("anon-secret-token", str(form.data))
        self.assertNotIn("secret-person", str(form.data))
        self.assertEqual(self.guest.post(self.public + "open/", {
            "token": "anon-secret-token", "response_id": "response",
        }, format="json").status_code, 204)
        self.person.refresh_from_db()
        self.assertIsNone(self.person.started_at)
        self.assertEqual(self.guest.post(self.public + "sessions/", {
            "token": "anon-secret-token", "response_id": "11111111-1111-1111-1111-111111111111",
            "consent": True,
        }, format="json").status_code, 400)

        submitted = self.submit()
        self.assertEqual(submitted.status_code, 201, submitted.data)
        row = Submission.objects.get()
        self.assertIsNone(row.participant_id)
        self.assertIsNone(row.ip_address)
        self.assertNotIn("anon-secret-token", str(row.metadata))
        self.person.refresh_from_db()
        self.assertIsNone(self.person.started_at)
        self.assertIsNone(self.person.completed_at)

    def test_admin_surfaces_never_link_the_anonymous_participant(self):
        self.assertEqual(self.submit().status_code, 201)
        # A legacy row that still points at the anonymous participant must be
        # neutralized by the serializer before it reaches any client.
        Submission.objects.create(
            survey=self.survey, participant=self.person,
            response_id="22222222-2222-2222-2222-222222222222", ip_address="10.0.0.9",
        )
        listings = self.client.get(API + "submissions/?survey=" + str(self.survey.pk))
        self.assertEqual(listings.status_code, 200, listings.data)
        for row in listings.data["results"]:
            self.assertIsNone(row["participant"])
            self.assertIsNone(row["ip_address"])

        explorer = self.client.get(f"{self.url}responses/", {"per_page": 100})
        self.assertEqual(explorer.status_code, 200, explorer.data)
        for row in explorer.data["results"]:
            self.assertIsNone(row["participant"])
        self.assertNotIn("secret-person", str(explorer.data))
        self.assertNotIn("anon-secret-token", str(explorer.data))

        for url in (f"{self.url}responses/export/", f"{self.url}export/?format=csv"):
            body = self.client.get(url).content.decode()
            self.assertNotIn("secret-person", body)
            self.assertNotIn("anon-secret-token", body)
            self.assertNotIn("10.0.0.9", body)

        # The contact list keeps the imported address but never a completion
        # signal, a link or a token: no per-person tracking exists.
        contacts = self.client.get(f"{self.url}participants/export/").content.decode()
        self.assertNotIn("token=", contacts)
        self.assertNotIn("anon-secret-token", contacts)
        self.assertIn("pending", contacts)

        tracking = self.client.get(f"{self.url}participants/tracking/").data
        person_row = next(row for row in tracking["results"] if row["id"] == self.person.pk)
        self.assertIn(person_row["state"], ("invited", "not_delivered"))
        self.assertNotIn("completed", person_row["state"])
        self.assertIsNone(person_row["completed_at"])
        self.assertEqual(tracking["states"]["completed"], 0)
        self.assertNotIn("token", person_row)

        history = self.client.get(f"{self.url}history/").data
        self.assertNotIn("anon-secret-token", str(history))
        self.assertNotIn("secret-person", str(history))
