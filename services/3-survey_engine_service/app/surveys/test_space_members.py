from django.contrib.auth.models import User
from django.test import TestCase

from .models import Membership, Survey
from .test_authoring import AuthoringFixture


class SpaceMembershipTests(AuthoringFixture, TestCase):
    path = "/api/v1/survey/spaces/"

    def setUp(self):
        super().setUp()
        self.editor = Membership.objects.create(
            user=User.objects.create_user("editor"), tenant_id="a", role="editor"
        )
        self.admin = Membership.objects.create(
            user=User.objects.create_user("admin"), tenant_id="a", role="admin"
        )
        self.viewer = Membership.objects.create(
            user=User.objects.create_user("viewer"), tenant_id="a", role="viewer"
        )
        result = self.client.post(self.path, {"name": "Private"}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["role"], "admin")
        self.space = result.data["id"]
        self.detail = f"{self.path}{self.space}/"
        self.members = self.detail + "members/"
        Survey.objects.filter(pk=self.survey.pk).update(space_id=self.space)

    def grant(self, username, role):
        return self.client.post(self.members, {"username": username, "role": role}, format="json")

    def test_invite_change_and_remove(self):
        self.assertEqual(self.client.get(self.members).data["candidates"], ["editor", "viewer"])
        self.client.force_authenticate(self.editor.user)
        self.assertEqual(self.client.get(self.path).data, [])
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.grant("editor", "viewer").status_code, 200)
        self.client.force_authenticate(self.editor.user)
        self.assertEqual(self.client.get(self.path).data[0]["role"], "viewer")
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertIn(self.client.patch(self.url, {"title": "Changed"}).status_code, [403, 404])
        self.assertIn(self.grant("editor", "admin").status_code, [403, 404])
        self.client.force_authenticate(self.user)
        self.assertEqual(self.grant("editor", "editor").status_code, 200)
        self.client.force_authenticate(self.editor.user)
        self.assertEqual(self.client.patch(self.url, {"title": "Changed"}).status_code, 200)
        self.assertIn(self.client.patch(self.detail, {"name": "Changed"}).status_code, [403, 404])
        self.assertEqual(self.client.get(self.members).status_code, 403)
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.post(self.members + "remove/", {"username": "editor"}).status_code, 200)
        self.client.force_authenticate(self.editor.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_limits_and_organization_removal(self):
        Membership.objects.create(user=User.objects.create_user("external"), tenant_id="b", role="admin")
        self.assertEqual(self.grant("external", "viewer").status_code, 404)
        self.assertEqual(self.grant("viewer", "editor").status_code, 400)
        self.assertEqual(self.grant("author", "viewer").status_code, 403)
        self.assertEqual(self.grant("admin", "viewer").status_code, 403)
        self.assertEqual(self.grant("editor", "admin").status_code, 200)
        self.client.force_authenticate(self.editor.user)
        self.assertEqual(self.grant("viewer", "viewer").status_code, 200)
        self.editor.role = "viewer"
        self.editor.save()
        self.assertEqual(self.client.get(self.path).data[0]["role"], "viewer")
        self.assertEqual(self.client.get(self.members).status_code, 403)
        account = self.editor.user
        self.editor.delete()
        Membership.objects.create(user=account, tenant_id="a", role="editor")
        self.assertEqual(self.client.get(self.path).data, [])
        self.client.force_authenticate(self.admin.user)
        self.assertEqual(self.client.get(self.path).data[0]["role"], "admin")
        self.assertEqual(self.client.get(self.members).status_code, 200)
