from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import (
    AuditEvent, Membership, Question, Section, Space, SpaceMembership, Survey, SurveyComment,
)
from .test_authoring import AuthoringFixture


class CommentFixture(AuthoringFixture):
    api = "/api/v1/survey/"

    def setUp(self):
        super().setUp()
        self.comments_url = self.url + "comments/"
        self.activity_url = self.url + "activity/"
        self.review_url = self.url + "review/"

    def make_member(self, name, role="editor", org="a"):
        user = User.objects.create_user(name)
        Membership.objects.create(user=user, tenant_id=org, role=role)
        return user

    def make_client(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def grant_space(self, user, role="viewer"):
        membership = Membership.objects.get(user=user, tenant_id=self.survey.tenant_id)
        space, _ = Space.objects.get_or_create(tenant_id=self.survey.tenant_id, name="Reviews")
        SpaceMembership.objects.get_or_create(
            space=space, membership=self.member, defaults={"role": "admin"}
        )
        SpaceMembership.objects.update_or_create(
            space=space, membership=membership, defaults={"role": role}
        )
        if self.survey.space_id != space.pk:
            self.survey.space = space
            self.survey.save(update_fields=["space"])
        return space

    def set_viewer_comments(self, value):
        settings = dict(self.survey.settings or {})
        settings["allow_viewer_comments"] = value
        self.survey.settings = settings
        self.survey.save(update_fields=["settings"])

    def post_comment(self, client=None, **data):
        return (client or self.client).post(self.comments_url, data, format="json")


class CommentApiTests(CommentFixture, TestCase):
    def test_create_list_threads_and_replies(self):
        revision = self.survey.revision
        response = self.post_comment(body="Check wording", question=self.score.pk)
        self.assertEqual(response.status_code, 201, response.data)
        parent = response.data
        self.assertEqual(parent["question"], self.score.pk)
        self.assertEqual(parent["question_text"], "Recommend?")
        self.assertEqual(parent["revision"], revision)
        self.assertEqual(parent["status"], "open")
        self.assertEqual(parent["parent"], None)
        self.assertEqual(parent["created_by_name"], "author")
        self.assertEqual(parent["created_by_id"], str(self.user.pk))
        self.assertEqual(parent["replies"], [])

        reply = self.post_comment(body="Agree, reword it", parent=parent["id"])
        self.assertEqual(reply.status_code, 201, reply.data)
        self.assertEqual(reply.data["parent"], parent["id"])
        self.assertEqual(reply.data["question"], self.score.pk)
        self.assertEqual(reply.data["question_text"], "Recommend?")

        listed = self.client.get(self.comments_url + f"?question={self.score.pk}")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.data["count"], 1)
        thread = listed.data["results"][0]
        self.assertEqual(thread["id"], parent["id"])
        self.assertEqual([item["body"] for item in thread["replies"]], ["Agree, reword it"])

        general = self.post_comment(body="General note")
        self.assertEqual(general.status_code, 201, general.data)
        self.assertIsNone(general.data["question"])
        self.assertIsNone(general.data["question_text"])
        self.assertEqual(self.client.get(self.comments_url).data["count"], 2)
        self.assertEqual(self.client.get(self.comments_url + f"?question={self.score.pk}").data["count"], 1)
        self.assertEqual(self.client.get(self.comments_url + "?status=open").data["count"], 2)
        self.assertEqual(self.client.get(self.comments_url + "?status=resolved").data["count"], 0)

        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, revision)
        self.assertEqual(AuditEvent.objects.filter(action="comment.create", detail__survey_id=self.survey.pk).count(), 3)

    def test_create_validation(self):
        other = Survey.objects.create(title="Other", tenant_id="a", created_by_id=str(self.user.pk))
        other_section = Section.objects.create(survey=other, title="Private")
        other_question = Question.objects.create(
            section=other_section, question_type="text", question_text="Foreign?"
        )
        other_comment = SurveyComment.objects.create(
            survey=other, body="Elsewhere", created_by_id=str(self.user.pk), created_by_name="author"
        )
        self.assertEqual(
            self.post_comment(body="Wrong question", question=other_question.pk).status_code, 400
        )
        self.assertEqual(self.post_comment(body="Wrong parent", parent=other_comment.pk).status_code, 400)
        self.assertEqual(self.post_comment(body="   ").status_code, 400)
        self.assertEqual(self.post_comment(body="x" * 4001).status_code, 400)
        self.assertEqual(self.post_comment(body="Bad id", question="abc").status_code, 400)
        self.assertEqual(self.post_comment(body="Missing parent", parent=999999).status_code, 400)

        parent = self.post_comment(body="Top level", question=self.score.pk)
        self.assertEqual(parent.status_code, 201, parent.data)
        reply = self.post_comment(body="First reply", parent=parent.data["id"])
        self.assertEqual(reply.status_code, 201, reply.data)
        nested = self.post_comment(body="Nested reply", parent=reply.data["id"])
        self.assertEqual(nested.status_code, 400)
        self.assertEqual(SurveyComment.objects.filter(survey=self.survey).count(), 2)
        self.assertEqual(self.client.get(self.comments_url + "?status=bogus").status_code, 400)
        self.assertEqual(self.client.get(self.comments_url + "?question=abc").status_code, 400)

    def test_viewer_commenting_requires_explicit_setting(self):
        viewer = self.make_member("reader", role="viewer")
        self.grant_space(viewer)
        client = self.make_client(viewer)

        self.assertEqual(client.get(self.comments_url).status_code, 200)
        self.assertEqual(client.get(self.activity_url).status_code, 200)
        self.assertEqual(self.post_comment(client=client, body="Let me in").status_code, 403)
        denied_question = client.patch(
            f"{self.api}questions/{self.score.pk}/", {"question_text": "Hacked"}, format="json"
        )
        self.assertEqual(denied_question.status_code, 403)

        self.set_viewer_comments("yes")
        self.assertEqual(self.post_comment(client=client, body="Still denied").status_code, 403)

        self.set_viewer_comments(True)
        created = self.post_comment(client=client, body="Viewer note", question=self.score.pk)
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["created_by_name"], "reader")

        own = client.patch(f"{self.api}comments/{created.data['id']}/", {"status": "resolved"}, format="json")
        self.assertEqual(own.status_code, 200, own.data)
        self.assertEqual(own.data["status"], "resolved")
        self.assertEqual(own.data["resolved_by_id"], str(viewer.pk))
        reopened = client.patch(f"{self.api}comments/{created.data['id']}/", {"status": "open"}, format="json")
        self.assertEqual(reopened.status_code, 200, reopened.data)
        self.assertIsNone(reopened.data["resolved_by_id"])
        self.assertIsNone(reopened.data["resolved_at"])

        editor_comment = self.post_comment(body="Editor note")
        self.assertEqual(editor_comment.status_code, 201, editor_comment.data)
        other_viewer = self.make_member("reader2", role="viewer")
        self.grant_space(other_viewer)
        other_client = self.make_client(other_viewer)
        self.assertEqual(
            other_client.patch(
                f"{self.api}comments/{editor_comment.data['id']}/", {"status": "resolved"}, format="json"
            ).status_code,
            403,
        )
        self.assertEqual(
            other_client.patch(
                f"{self.api}comments/{created.data['id']}/", {"status": "resolved"}, format="json"
            ).status_code,
            403,
        )
        self.assertEqual(other_client.delete(f"{self.api}comments/{created.data['id']}/").status_code, 403)
        self.assertEqual(client.delete(f"{self.api}comments/{created.data['id']}/").status_code, 204)

    def test_editor_resolve_reopen_edit_and_cascade_delete(self):
        parent = self.post_comment(body="Needs work", question=self.score.pk)
        self.assertEqual(parent.status_code, 201, parent.data)
        reply = self.post_comment(body="Details", parent=parent.data["id"])
        self.assertEqual(reply.status_code, 201, reply.data)
        url = f"{self.api}comments/{parent.data['id']}/"

        resolved = self.client.patch(url, {"status": "resolved"}, format="json")
        self.assertEqual(resolved.status_code, 200, resolved.data)
        self.assertEqual(resolved.data["status"], "resolved")
        self.assertEqual(resolved.data["resolved_by_id"], str(self.user.pk))
        self.assertIsNotNone(resolved.data["resolved_at"])
        self.assertEqual([item["id"] for item in resolved.data["replies"]], [reply.data["id"]])

        reopened = self.client.patch(url, {"status": "open"}, format="json")
        self.assertEqual(reopened.status_code, 200, reopened.data)
        self.assertIsNone(reopened.data["resolved_by_id"])
        self.assertIsNone(reopened.data["resolved_at"])

        edited = self.client.patch(url, {"body": "Updated wording"}, format="json")
        self.assertEqual(edited.status_code, 200, edited.data)
        self.assertEqual(edited.data["body"], "Updated wording")
        self.assertEqual(self.client.patch(url, {"status": "bogus"}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(url, {}, format="json").status_code, 400)
        self.assertEqual(self.client.patch(url, {"body": ""}, format="json").status_code, 400)

        admin = self.make_member("owner", role="admin")
        admin_client = self.make_client(admin)
        self.assertEqual(
            admin_client.patch(url, {"status": "resolved"}, format="json").status_code, 200
        )
        self.assertEqual(admin_client.delete(url).status_code, 204)
        self.assertFalse(SurveyComment.objects.filter(pk=reply.data["id"]).exists())
        self.assertFalse(SurveyComment.objects.filter(pk=parent.data["id"]).exists())
        self.assertTrue(AuditEvent.objects.filter(action="comment.delete", object_id=str(parent.data["id"])).exists())

    def test_other_tenant_gets_404(self):
        comment = self.post_comment(body="Private", question=self.score.pk)
        self.assertEqual(comment.status_code, 201, comment.data)
        outsider = self.make_member("outsider", role="admin", org="b")
        client = self.make_client(outsider)
        comment_url = f"{self.api}comments/{comment.data['id']}/"
        self.assertEqual(client.get(self.comments_url).status_code, 404)
        self.assertEqual(client.get(self.activity_url).status_code, 404)
        self.assertEqual(client.post(self.comments_url, {"body": "Hi"}, format="json").status_code, 404)
        self.assertEqual(client.post(self.review_url, {"status": "draft"}, format="json").status_code, 404)
        self.assertEqual(client.patch(comment_url, {"status": "resolved"}, format="json").status_code, 404)
        self.assertEqual(client.delete(comment_url).status_code, 404)

    def test_activity_feed_is_scoped_sanitized_and_paginated(self):
        parent = self.post_comment(body="Review me", question=self.score.pk)
        self.post_comment(body="Reply", parent=parent.data["id"])
        self.client.post(self.review_url, {"status": "in_review", "note": "Ready"}, format="json")
        other = Survey.objects.create(title="Elsewhere", tenant_id="a", created_by_id=str(self.user.pk))
        AuditEvent.objects.create(
            tenant_id="a", user=self.user, action="update.survey", object_id=str(other.pk),
            detail={"model": "survey", "survey_id": other.pk},
        )
        AuditEvent.objects.create(
            tenant_id="b", user=self.user, action="update.survey", object_id=str(self.survey.pk),
            detail={"model": "survey", "survey_id": self.survey.pk},
        )
        AuditEvent.objects.create(
            tenant_id="a", user=self.user, action="review.survey", object_id=str(self.survey.pk),
            detail={"model": "survey", "survey_id": self.survey.pk, "secret": "do-not-leak", "token": "abc"},
        )

        response = self.client.get(self.activity_url)
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data["results"]
        self.assertEqual(response.data["count"], 4)
        self.assertEqual(
            [row["action"] for row in results],
            ["review.survey", "review.survey", "comment.create", "comment.create"],
        )
        self.assertEqual(results[0]["user"], "author")
        self.assertEqual(results[0]["model"], "survey")
        self.assertEqual(results[0]["detail"], {"model": "survey", "survey_id": self.survey.pk})
        self.assertNotIn("secret", results[0]["detail"])
        self.assertNotIn("token", results[0]["detail"])
        comment_event = results[2]
        self.assertEqual(comment_event["detail"], {
            "model": "surveycomment", "survey_id": self.survey.pk, "question_id": self.score.pk,
        })
        self.assertTrue(all(row["action"] != "update.survey" for row in results))
        timestamps = [row["created_at"] for row in results]
        self.assertEqual(timestamps, sorted(timestamps, reverse=True))
        self.assertEqual(self.client.get(self.activity_url + "?page=0").status_code, 400)
        self.assertEqual(self.client.get(self.activity_url + "?page=abc").status_code, 400)

        AuditEvent.objects.bulk_create([
            AuditEvent(
                tenant_id="a", user=self.user, action="update.question", object_id=str(index),
                detail={"model": "question", "survey_id": self.survey.pk, "question_id": self.score.pk},
            )
            for index in range(55)
        ])
        first = self.client.get(self.activity_url + "?page=1").data
        second = self.client.get(self.activity_url + "?page=2").data
        self.assertEqual(first["count"], 59)
        self.assertEqual(len(first["results"]), 50)
        self.assertEqual(len(second["results"]), 9)
        self.assertEqual(second["results"][0]["detail"]["question_id"], self.score.pk)

    def test_review_status_contract(self):
        revision = self.survey.revision
        response = self.client.post(
            self.review_url, {"status": "in_review", "note": "Please review"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["status"], "in_review")
        self.assertEqual(response.data["note"], "Please review")
        self.assertEqual(response.data["by_id"], str(self.user.pk))
        self.assertEqual(response.data["revision"], revision)
        self.assertTrue(response.data["at"])
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, revision)
        stored = self.survey.settings["review"]
        self.assertEqual(stored["status"], "in_review")
        self.assertEqual(stored["note"], "Please review")
        self.assertEqual(stored["by_id"], str(self.user.pk))
        self.assertEqual(stored["revision"], revision)

        detail = self.client.get(self.url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["settings"]["review"]["status"], "in_review")

        approved = self.client.post(self.review_url, {"status": "approved"}, format="json")
        self.assertEqual(approved.status_code, 200, approved.data)
        self.assertEqual(approved.data["note"], "")
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.settings["review"]["status"], "approved")
        self.assertEqual(self.survey.revision, revision)
        self.assertTrue(AuditEvent.objects.filter(action="review.survey", detail__survey_id=self.survey.pk).exists())

        self.assertEqual(self.client.post(self.review_url, {"status": "bogus"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.review_url, {}, format="json").status_code, 400)
        self.assertEqual(
            self.client.post(self.review_url, {"status": "draft", "note": "x" * 501}, format="json").status_code, 400
        )
        self.assertEqual(
            self.client.post(self.review_url, {"status": "draft", "note": 7}, format="json").status_code, 400
        )
        self.assertEqual(self.client.post(self.review_url, ["draft"], format="json").status_code, 400)

        viewer = self.make_member("reader", role="viewer")
        self.grant_space(viewer)
        viewer_client = self.make_client(viewer)
        self.assertEqual(
            viewer_client.post(self.review_url, {"status": "approved"}, format="json").status_code, 403
        )
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.settings["review"]["status"], "approved")
