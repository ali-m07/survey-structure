from django.test import TestCase
from .test_authoring import AuthoringFixture
from .models import Space, Submission, Survey


class SpaceTests(AuthoringFixture, TestCase):
    path = "/api/v1/survey/spaces/"

    def test_move_live_survey(self):
        result = self.client.post(self.path, {"name": "Research"}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        space = result.data["id"]
        url = f"{self.path}{space}/"
        self.assertEqual(self.client.patch(url, {"name": "Team"}).status_code, 200)
        self.assertEqual(self.client.post(self.path, {"name": "team"}).status_code, 400)
        self.survey.status = "active"
        self.survey.save()
        submission = Submission.objects.create(survey=self.survey)
        for dest in (space, None):
            result = self.client.post(self.url + "move/", {"space": dest}, format="json")
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(self.client.get(self.url).data["space"], dest)
            self.assertTrue(Submission.objects.filter(pk=submission.pk, survey=self.survey, survey__status="active").exists())
            if dest:
                self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_scope_and_roles(self):
        foreign = Space.objects.create(tenant_id="b", name="Private")
        self.assertEqual(self.client.get(self.path).data, [])
        self.assertEqual(self.client.post(self.url + "move/", {"space": foreign.pk}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(f"{self.path}{foreign.pk}/").status_code, 404)
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.client.post(self.path, {"name": "Test"}).status_code, 403)
        self.assertEqual(self.client.post(self.url + "move/", {"space": None}, format="json").status_code, 403)

    def test_create_in_space(self):
        space = Space.objects.get(pk=self.client.post(self.path, {"name": "Research"}).data["id"])
        result = self.client.post("/api/v1/survey/surveys/", {"title": "New", "space": space.pk}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(Survey.objects.get(pk=result.data["id"]).space, space)
