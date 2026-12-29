from django.contrib.auth.models import User
from django.test import TestCase

from .models import (
    Answer, DEIQuestionSet, Membership, Participant, RealTimeResponse,
    Submission, Survey,
)
from .test_authoring import AuthoringFixture


class SpaceAccessTests(AuthoringFixture, TestCase):
    api = "/api/v1/survey/"

    def setUp(self):
        super().setUp()
        self.editor = self.make_member("colleague")
        self.admin = self.make_member("owner", role="admin")
        self.outside = self.make_member("outside", org="b")
        result = self.post(self.api + "spaces/", name="Restricted")
        self.assertEqual(result.status_code, 201, result.data)
        self.space = result.data["id"]
        self.space_url = f"{self.api}spaces/{self.space}/"
        self.members = self.space_url + "members/"
        self.assertEqual(self.post(self.url + "move/", space=self.space).status_code, 200)
        self.survey.refresh_from_db()

    def make_member(self, name, role="editor", org="a"):
        user = User.objects.create_user(name)
        Membership.objects.create(user=user, tenant_id=org, role=role)
        return user

    def post(self, url, **data):
        return self.client.post(url, data, format="json")

    def denied(self, response):
        self.assertIn(response.status_code, (403, 404))

    def grant(self, role):
        self.client.force_authenticate(self.user)
        response = self.post(self.members, username=self.editor.username, role=role)
        self.assertIn(response.status_code, (200, 201), response.data)
        self.client.force_authenticate(self.editor)

    def ids(self, collection):
        response = self.client.get(self.api + collection + "/")
        self.assertEqual(response.status_code, 200)
        items = response.data
        return {row["id"] for row in (items if isinstance(items, list) else items["results"])}

    def test_isolation_in_lists_details_and_reports(self):
        submission = Submission.objects.create(survey=self.survey)
        private = {
            "spaces": self.space,
            "surveys": self.survey.pk,
            "sections": self.section.pk,
            "questions": self.score.pk,
            "participants": Participant.objects.create(
                survey=self.survey, email="a@example.org", token="private"
            ).pk,
            "submissions": submission.pk,
            "answers": Answer.objects.create(submission=submission, question=self.score).pk,
            "realtime-responses": RealTimeResponse.objects.create(
                survey=self.survey, question=self.score
            ).pk,
            "dei-question-sets": DEIQuestionSet.objects.create(survey=self.survey, name="Team").pk,
        }
        shared = Survey.objects.create(tenant_id="a", title="Personal", created_by_id=str(self.editor.pk))
        self.client.force_authenticate(self.editor)
        self.assertIn(shared.pk, self.ids("surveys"))
        for resource, pk in private.items():
            with self.subTest(resource=resource):
                self.assertNotIn(pk, self.ids(resource))
                self.denied(self.client.get(f"{self.api}{resource}/{pk}/"))
        for action in ("analytics", "export", "statistics", "history", "qr", "webhooks"):
            with self.subTest(action=action):
                self.denied(self.client.get(self.url + action + "/"))
        self.denied(self.post(self.url + "duplicate/"))
        self.denied(self.post(self.url + "move/", space=None))
        self.assertIn(self.post(self.api + "templates/", survey=self.survey.pk).status_code,
                      (400, 403, 404))
        self.assertEqual(Survey.objects.get(pk=self.survey.pk).space_id, self.space)

    def test_cannot_write_into_hidden_space_through_parent_ids(self):
        shared = Survey.objects.create(tenant_id="a", title="Personal", created_by_id=str(self.editor.pk))
        self.client.force_authenticate(self.editor)
        for endpoint, data in (
            ("surveys/", {"title": "New", "space": self.space}),
            (f"surveys/{shared.pk}/move/", {"space": self.space}),
            ("sections/", {"survey": self.survey.pk, "title": "New"}),
            ("questions/", {"section": self.section.pk, "question_text": "New", "question_type": "text"}),
            ("participants/", {"survey": self.survey.pk, "email": "new@example.org"}),
        ):
            with self.subTest(endpoint=endpoint):
                self.assertIn(self.post(self.api + endpoint, **data).status_code, (400, 403, 404))
        shared.refresh_from_db()
        self.assertIsNone(shared.space_id)
        self.assertEqual(self.survey.sections.count(), 1)
        self.assertEqual(self.section.questions.count(), 1)
        self.assertFalse(self.survey.participants.exists())

    def test_membership_lifecycle(self):
        response = self.client.get(self.members)
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.editor.username, response.data["candidates"])
        self.assertNotIn(self.outside.username, response.data["candidates"])
        self.assertIn(self.post(self.members, username=self.outside.username, role="editor").status_code,
                      (400, 403, 404))
        self.grant("viewer")
        self.assertIn(self.survey.pk, self.ids("surveys"))
        self.assertIs(self.client.get(self.url).data["can_edit"], False)
        self.assertEqual(self.client.get(self.url + "analytics/").status_code, 200)
        self.denied(self.client.patch(self.url, {"title": "Denied"}))
        self.denied(self.post(self.url + "move/", space=None))
        self.denied(self.client.patch(self.space_url, {"name": "Denied"}))
        self.denied(self.post(self.members, username=self.editor.username, role="admin"))
        self.grant("editor")
        self.assertIs(self.client.get(self.url).data["can_edit"], True)
        self.assertEqual(self.client.patch(self.url, {"title": "Allowed"}).status_code, 200)
        self.denied(self.post(self.members, username=self.editor.username, role="admin"))
        self.client.force_authenticate(self.admin)
        self.assertIn(self.survey.pk, self.ids("surveys"))
        self.assertIn(self.post(self.members + "remove/", username=self.editor.username).status_code,
                      (200, 204))
        self.client.force_authenticate(self.editor)
        self.assertNotIn(self.space, self.ids("spaces"))
        self.denied(self.client.get(self.url))
        self.denied(self.client.get(self.url + "analytics/"))

    def test_organization_demotion_limits_existing_grant(self):
        self.grant("admin")
        self.assertEqual(self.client.get(self.members).status_code, 200)
        Membership.objects.filter(user=self.editor, tenant_id="a").update(role="viewer")
        self.denied(self.client.patch(self.url, {"title": "Denied"}))
        self.denied(self.client.patch(self.space_url, {"name": "Denied"}))
        self.denied(self.post(self.members + "remove/", username=self.user.username))

    def test_template_follows_source_space_permissions(self):
        response = self.post(self.api + "templates/", survey=self.survey.pk, name="Team")
        self.assertEqual(response.status_code, 201)
        template_id = response.data["id"]
        create = f"{self.api}templates/{template_id}/use/"
        self.client.force_authenticate(self.editor)
        self.assertNotIn(template_id, self.ids("templates"))
        self.denied(self.post(create))
        self.grant("viewer")
        self.denied(self.post(create))
        self.grant("editor")
        self.assertIn(template_id, self.ids("templates"))
        self.assertEqual(self.post(create, title="Team copy").status_code, 201)
        self.assertEqual(Survey.objects.get(title="Team copy").space_id, self.space)

    def test_admin_protections_and_role_validation(self):
        viewer = self.make_member("reader", role="viewer")
        for account in (self.user, self.admin):
            self.denied(self.post(self.members + "remove/", username=account.username))
        self.assertEqual(self.post(self.members, username=viewer.username, role="editor").status_code, 400)
        self.assertEqual(self.post(self.members, username=self.editor.username, role="invalid").status_code, 400)
        self.client.force_authenticate(viewer)
        self.assertNotIn(self.space, self.ids("spaces"))

    def test_unassigned_surveys_are_not_shared_and_templates_follow_access(self):
        personal = Survey.objects.create(tenant_id="a", title="Personal", created_by_id=str(self.user.pk))
        template = self.post(self.api + "templates/", survey=self.survey.pk)
        self.assertEqual(template.status_code, 201)
        self.client.force_authenticate(self.editor)
        self.denied(self.client.get(f"{self.api}surveys/{personal.pk}/"))
        self.assertEqual(self.client.get(self.api + "templates/").data, [])
        self.denied(self.post(self.api + f"templates/{template.data['id']}/use/"))
        self.grant("editor")
        self.assertEqual(self.post(self.url + "move/", space=None).status_code, 400)
        self.assertEqual(self.survey.space_id, self.space)
