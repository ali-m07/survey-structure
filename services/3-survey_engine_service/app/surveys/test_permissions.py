from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .apis.access import (
    ORG_ROLE_DEFAULTS, PERMISSIONS, SPACE_ROLE_DEFAULTS, permissions_for,
)
from .models import (
    Answer, AuditEvent, Membership, Participant, Question, Section,
    Space, SpaceMembership, Submission, Survey,
)
from .test_authoring import AuthoringFixture

API = "/api/v1/survey/"


class PermissionFixture(AuthoringFixture, TestCase):
    def make_member(self, name, role="editor", permissions=None, org="a"):
        user = User.objects.create_user(name)
        member = Membership.objects.create(
            user=user, tenant_id=org, role=role, permissions=permissions or {}
        )
        client = APIClient()
        client.force_authenticate(user)
        return member, client

    def personal_survey(self, owner, title="Personal"):
        survey = Survey.objects.create(title=title, tenant_id="a", created_by_id=str(owner.pk))
        section = Section.objects.create(survey=survey, title="S")
        question = Question.objects.create(section=section, question_type="nps", question_text="Q")
        return survey, section, question

    def add_response(self, survey, question):
        submission = Submission.objects.create(survey=survey)
        Answer.objects.create(submission=submission, question=question)
        return submission


class DefaultPermissionTests(PermissionFixture):
    def test_role_defaults_match_compatibility_mapping(self):
        admin = Membership(role="admin", permissions={})
        editor = Membership(role="editor", permissions={})
        viewer = Membership(role="viewer", permissions={})
        self.assertEqual(permissions_for(admin), set(PERMISSIONS))
        self.assertEqual(permissions_for(editor), set(PERMISSIONS) - {"manage_space", "manage_members", "manage_integrations"})
        self.assertNotIn("manage_members", permissions_for(editor))
        self.assertIn("edit_surveys", permissions_for(editor))
        self.assertEqual(permissions_for(viewer), {"view_analytics", "view_responses", "export"})
        self.assertNotIn("view_identity", permissions_for(viewer))
        self.assertNotIn("view_invitations", permissions_for(viewer))
        self.assertEqual(
            SPACE_ROLE_DEFAULTS["viewer"], frozenset({"view_analytics", "view_responses", "export"})
        )
        self.assertNotIn("manage_space", SPACE_ROLE_DEFAULTS["editor"])
        self.assertNotIn("manage_members", SPACE_ROLE_DEFAULTS["editor"])
        self.assertEqual(set(SPACE_ROLE_DEFAULTS["admin"]), set(PERMISSIONS))

    def test_space_intersection_and_org_cap(self):
        space = Space.objects.create(tenant_id="a", name="Scoped")
        editor, _ = self.make_member("space_editor")
        viewer, _ = self.make_member("space_viewer", role="viewer")
        admin, _ = self.make_member("space_admin", role="admin")
        SpaceMembership.objects.create(space=space, membership=editor, role="editor")
        SpaceMembership.objects.create(space=space, membership=viewer, role="editor")
        SpaceMembership.objects.create(space=space, membership=admin, role="viewer")
        self.assertEqual(permissions_for(editor, space), set(PERMISSIONS) - {"manage_space", "manage_members", "manage_integrations"})
        # An org viewer stays capped even when the space grant says editor.
        self.assertEqual(permissions_for(viewer, space), {"view_analytics", "view_responses", "export"})
        # An org admin keeps the full admin scope regardless of the space row.
        self.assertEqual(permissions_for(admin, space), set(PERMISSIONS))
        # A non-admin without a space grant has no space-scoped permissions.
        stranger, _ = self.make_member("stranger")
        self.assertEqual(permissions_for(stranger, space), set())

    def test_editor_cannot_manage_members_and_viewer_is_limited(self):
        response = self.client.post(
            API + "members/", {"username": self.user.username, "role": "admin"}, format="json"
        )
        self.assertEqual(response.status_code, 403)
        viewer_member, viewer_client = self.make_member("reader", role="viewer")
        survey, _, question = self.personal_survey(viewer_member.user)
        self.add_response(survey, question)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/analytics/").status_code, 200)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/responses/").status_code, 200)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/export/?format=csv").status_code, 200)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/participants/tracking/").status_code, 403)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/participants/export/").status_code, 403)
        self.assertEqual(viewer_client.get(f"{API}participants/").status_code, 403)


class OverrideEnforcementTests(PermissionFixture):
    def setUp(self):
        super().setUp()
        self.submission = self.add_response(self.survey, self.score)

    def test_revoke_view_responses_blocks_raw_responses_but_not_analytics(self):
        self.member.permissions = {"view_responses": False}
        self.member.save()
        self.assertEqual(self.client.get(API + "submissions/").status_code, 403)
        self.assertEqual(self.client.get(API + "answers/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "responses/").status_code, 403)
        self.assertEqual(self.client.get(self.url + f"responses/{self.submission.pk}/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "analytics/").status_code, 200)
        self.assertEqual(self.client.get(self.url + "statistics/").status_code, 200)

    def test_revoke_export_blocks_downloads(self):
        self.member.permissions = {"export": False}
        self.member.save()
        self.assertEqual(self.client.get(self.url + "export/?format=csv").status_code, 403)
        self.assertEqual(self.client.get(self.url + "metrics/export/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "responses/export/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "participants/export/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "analytics/").status_code, 200)

    def test_revoke_view_identity_blocks_identity_endpoints(self):
        self.member.permissions = {"view_identity": False}
        self.member.save()
        self.assertEqual(self.client.get(API + "participants/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "participants/tracking/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "participants/export/").status_code, 403)
        self.assertEqual(self.client.get(self.url + "analytics/").status_code, 200)

    def test_viewer_override_revoke_analytics(self):
        viewer_member, viewer_client = self.make_member(
            "reader", role="viewer", permissions={"view_analytics": False}
        )
        survey, _, _ = self.personal_survey(viewer_member.user)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/analytics/").status_code, 403)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/responses/").status_code, 200)

    def test_viewer_override_grant_view_identity_still_read_only(self):
        viewer_member, viewer_client = self.make_member(
            "reader", role="viewer", permissions={"view_identity": True}
        )
        survey, _, _ = self.personal_survey(viewer_member.user)
        Participant.objects.create(survey=survey, email="person@example.org", token="tok")
        listing = viewer_client.get(API + "participants/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(viewer_client.post(
            API + "participants/", {"survey": survey.pk, "email": "new@example.org"}, format="json"
        ).status_code, 403)
        self.assertEqual(viewer_client.get(f"{API}surveys/{survey.pk}/participants/tracking/").status_code, 200)

    def test_publish_and_edit_overrides(self):
        self.member.permissions = {"publish_surveys": False, "edit_surveys": False}
        self.member.save()
        self.assertEqual(self.client.post(self.url + "publish/", {}, format="json").status_code, 403)
        self.assertEqual(self.client.post(self.url + "duplicate/", {}, format="json").status_code, 403)
        self.assertEqual(self.client.patch(self.url, {"title": "Nope"}, format="json").status_code, 403)
        self.assertEqual(self.client.post(
            self.url + "bulk-questions/", {"questions": [{"question_text": "Q"}]}, format="json"
        ).status_code, 403)
        self.assertEqual(self.client.post(
            self.url + "review/", {"status": "in_review"}, format="json"
        ).status_code, 403)
        self.assertEqual(self.client.post(
            self.url + "translations/fr/", {"version": "x", "values": {}}, format="json"
        ).status_code, 403)
        self.assertEqual(self.client.post(API + "question-bank/", {
            "title": "Bank", "questions": [{"question_text": "Q"}],
        }, format="json").status_code, 403)

    def test_editor_review_override_grant_works(self):
        self.member.permissions = {"edit_surveys": False}
        self.member.save()
        self.assertEqual(self.client.post(
            self.url + "review/", {"status": "in_review"}, format="json"
        ).status_code, 403)
        self.member.permissions = {"edit_surveys": True}
        self.member.save()
        self.assertEqual(self.client.post(
            self.url + "review/", {"status": "in_review"}, format="json"
        ).status_code, 200)
        self.assertEqual(self.client.post(
            self.url + "translations/fr/", {"version": "stale", "values": {}}, format="json"
        ).status_code, 409)


class SpaceNarrowingTests(PermissionFixture):
    def setUp(self):
        super().setUp()
        result = self.client.post(API + "spaces/", {"name": "Scoped"}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.space = Space.objects.get(pk=result.data["id"])
        self.space_members = f"{API}spaces/{self.space.pk}/members/"

    def test_space_override_narrows_responses_but_keeps_analytics(self):
        SpaceMembership.objects.update_or_create(
            space=self.space, membership=self.member,
            defaults={"role": "editor", "permissions": {"view_responses": False}},
        )
        Survey.objects.filter(pk=self.survey.pk).update(space=self.space)
        submission = self.add_response(self.survey, self.score)
        self.assertEqual(self.client.get(self.url + "analytics/").status_code, 200)
        self.assertEqual(self.client.get(self.url + "export/?format=csv").status_code, 200)
        self.assertEqual(self.client.get(self.url + "responses/").status_code, 403)
        self.assertEqual(self.client.get(self.url + f"responses/{submission.pk}/").status_code, 403)
        self.assertEqual(self.client.get(API + "submissions/").status_code, 403)

    def test_space_override_cannot_widen_org_viewer(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        Survey.objects.filter(pk=self.survey.pk).update(space=self.space)
        response = self.client.post(self.space_members, {
            "username": viewer.user.username, "role": "viewer",
            "permissions": {"edit_surveys": True},
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data["members"] if item["username"] == "reader")
        self.assertEqual(row["permissions"], {})
        self.assertNotIn("edit_surveys", row["effective_permissions"])
        self.assertIn("view_responses", row["effective_permissions"])
        self.assertEqual(viewer_client.patch(self.url, {"title": "Nope"}, format="json").status_code, 403)
        self.assertEqual(viewer_client.get(self.url + "analytics/").status_code, 200)
        self.assertEqual(viewer_client.get(self.url + "responses/").status_code, 200)

    def test_space_permissions_validation_and_directory(self):
        viewer, _ = self.make_member("reader", role="viewer")
        self.assertEqual(self.client.post(self.space_members, {
            "username": viewer.user.username, "role": "viewer",
            "permissions": {"bogus": True},
        }, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.space_members, {
            "username": viewer.user.username, "role": "viewer",
            "permissions": {"view_responses": "no"},
        }, format="json").status_code, 400)
        response = self.client.post(self.space_members, {
            "username": viewer.user.username, "role": "viewer",
            "permissions": {"view_responses": False},
        }, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data["members"] if item["username"] == "reader")
        self.assertEqual(row["permissions"], {"view_responses": False})
        self.assertEqual(
            row["effective_permissions"], ["export", "view_analytics"]
        )
        directory = self.client.get(self.space_members)
        self.assertEqual(directory.status_code, 200)
        self.assertTrue(all("effective_permissions" in item for item in directory.data["members"]))


class AdminPermissionApiTests(PermissionFixture):
    def setUp(self):
        super().setUp()
        self.admin_member, self.admin_client = self.make_member("owner", role="admin")
        from django.utils import timezone
        from .models import AdminMFA
        AdminMFA.objects.create(user=self.admin_member.user, confirmed_at=timezone.now())

    def test_list_includes_permissions_and_effective_set(self):
        response = self.admin_client.get(API + "members/")
        self.assertEqual(response.status_code, 200)
        row = next(item for item in response.data if item["id"] == self.member.id)
        self.assertEqual(row["user__username"], "author")
        self.assertEqual(row["role"], "editor")
        self.assertEqual(row["permissions"], {})
        self.assertEqual(set(row["effective_permissions"]), set(ORG_ROLE_DEFAULTS["editor"]))

    def test_admin_sets_permissions_and_audits(self):
        url = f"{API}members/{self.member.id}/permissions/"
        response = self.admin_client.post(url, {"permissions": {"view_responses": False}}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["id"], self.member.id)
        self.assertEqual(response.data["username"], "author")
        self.assertEqual(response.data["role"], "editor")
        self.assertEqual(response.data["permissions"], {"view_responses": False})
        self.assertNotIn("view_responses", response.data["effective_permissions"])
        self.assertIn("view_analytics", response.data["effective_permissions"])
        self.member.refresh_from_db()
        self.assertEqual(self.member.permissions, {"view_responses": False})
        event = AuditEvent.objects.get(action="update.membership_permissions", object_id=str(self.member.id))
        self.assertIn("view_responses", event.detail["changed"])
        self.assertNotIn("view_responses", str(event.detail.get("secrets", "")))

    def test_permission_endpoint_authorization_and_validation(self):
        url = f"{API}members/{self.member.id}/permissions/"
        self.assertEqual(self.client.post(
            url, {"permissions": {"view_responses": False}}, format="json"
        ).status_code, 403)
        self.assertEqual(self.admin_client.post(url, {"permissions": {"nope": True}}, format="json").status_code, 400)
        self.assertEqual(self.admin_client.post(
            url, {"permissions": {"view_responses": "false"}}, format="json"
        ).status_code, 400)
        self.assertEqual(self.admin_client.post(url, {"permissions": []}, format="json").status_code, 400)
        self.assertEqual(self.admin_client.post(url, {}, format="json").status_code, 400)

    def test_last_admin_guard_and_other_tenant_404(self):
        admin_url = f"{API}members/{self.admin_member.id}/"
        self.assertEqual(self.admin_client.post(
            API + "members/", {"username": "owner", "role": "editor"}, format="json"
        ).status_code, 400)
        self.assertEqual(self.admin_client.delete(admin_url).status_code, 400)
        other_member, _ = self.make_member("outsider", role="admin", org="b")
        self.assertEqual(self.admin_client.post(
            f"{API}members/{other_member.id}/permissions/",
            {"permissions": {"view_responses": False}}, format="json",
        ).status_code, 404)

    def test_member_create_accepts_validated_permissions(self):
        response = self.admin_client.post(API + "members/", {
            "username": self.user.username, "role": "editor",
            "permissions": {"export": False},
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.member.refresh_from_db()
        self.assertEqual(self.member.permissions, {"export": False})
        self.assertNotIn("export", response.data["effective_permissions"])
        self.assertEqual(self.admin_client.post(API + "members/", {
            "username": self.user.username, "role": "editor",
            "permissions": {"export": "no"},
        }, format="json").status_code, 400)

    def test_admin_without_view_responses_override_is_denied(self):
        self.admin_member.permissions = {"view_responses": False}
        self.admin_member.save()
        self.add_response(self.survey, self.score)
        self.assertEqual(self.admin_client.get(self.url + "responses/").status_code, 403)
        self.assertEqual(self.admin_client.get(API + "submissions/").status_code, 403)
        self.assertEqual(self.admin_client.get(self.url + "analytics/").status_code, 200)
        self.assertEqual(self.admin_client.get(self.url + "participants/tracking/").status_code, 200)


class ViewerTranslationTests(PermissionFixture):
    def test_viewer_cannot_read_or_write_translations(self):
        viewer_member, viewer_client = self.make_member("reader", role="viewer")
        survey, _, _ = self.personal_survey(viewer_member.user)
        endpoint = f"{API}surveys/{survey.pk}/translations/fr/"
        self.assertEqual(viewer_client.get(endpoint).status_code, 403)
        self.assertEqual(viewer_client.post(
            endpoint, {"version": "x", "values": {}}, format="json"
        ).status_code, 403)
