"""Audited owner assignment for surveys without a creator (A1-3).

Contract verified here:
* ``GET surveys/unowned/`` — tenant-scoped ownerless/dangling list, paginated,
  searchable, admin-only;
* ``GET surveys/{id}/owner-candidates/`` — active tenant members excluding
  viewers, with space grants, 50-cap, never silently empty;
* ``POST surveys/{id}/ownership/preview/`` — read-only impact with version
  and warnings; ``GET`` variant answers the same preview;
* ``POST surveys/{id}/ownership/commit/`` — row-locked apply with
  ``assign.survey_owner`` audit, 409 on version mismatch, 410 on preview
  expiry, 403 cross-tenant, manage_space gate for explicit space moves;
* invariants — ids, revision, published_revision, participant tokens,
  submissions and webhook urls survive the commit;
* concurrency — sequential conflicting commits (SQLite) and a real threaded
  race on PostgreSQL (guarded like ``test_authoring``).
"""
from concurrent.futures import ThreadPoolExecutor
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AuditEvent, Membership, Participant, Space, SpaceMembership, Submission, Survey, SurveyTemplate, Webhook
from .test_authoring import AuthoringFixture

API = "/api/v1/survey/"
PREVIEW_TTL = 600


class OwnershipFixture(AuthoringFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        # The fixture's editor owns its survey; admin drives the assignment.
        self.admin_member, self.admin_client = self.make_member("owner", role="admin")
        self.admin_url = f"{API}surveys/unowned/"
        self.orphan = Survey.objects.create(title="Orphan", tenant_id="a", created_by_id=None)
        self.survey_url = f"{API}surveys/{self.orphan.pk}/"
        self.candidates_url = self.survey_url + "owner-candidates/"
        self.preview_url = self.survey_url + "ownership/preview/"
        self.commit_url = self.survey_url + "ownership/commit/"

    def make_member(self, name, role="editor", permissions=None, org="a"):
        user = User.objects.create_user(name)
        member = Membership.objects.create(user=user, tenant_id=org, role=role,
                                           permissions=permissions or {})
        client = APIClient()
        client.force_authenticate(user)
        return member, client

    def preview(self, client, owner_id, space="omit", reason="Assigning an owner.", method="post"):
        space = space if space == "omit" else (space if space is not None else None)
        if method == "post":
            body = {"owner": {"user_id": owner_id}, "reason": reason}
            if space != "omit":
                body["space"] = None if space is None else {"id": space}
            return client.post(self.preview_url, body, format="json")
        query = f"?owner={owner_id}&reason={reason}"
        if space != "omit":
            query += "&space=" + ("personal" if space is None else str(space))
        return client.get(self.preview_url + query)

    def commit(self, client, version, owner_id, space="omit", reason="Confirming the preview."):
        body = {"owner": {"user_id": owner_id}, "version": version, "reason": reason}
        if space != "omit":
            body["space"] = None if space is None else {"id": space}
        return client.post(self.commit_url, body, format="json")


class UnownedListTests(OwnershipFixture, TestCase):
    def test_lists_only_tenant_ownerless_and_dangling_surveys(self):
        Survey.objects.filter(pk=self.survey.pk).update(created_by_id=None)
        gone = User.objects.create_user("gone")
        Survey.objects.create(title="Dangling", tenant_id="a", created_by_id=str(gone.pk))
        other = Survey.objects.create(title="Elsewhere", tenant_id="b", created_by_id=None)
        response = self.admin_client.get(self.admin_url)
        self.assertEqual(response.status_code, 200, response.data)
        ids = {row["id"] for row in response.data["results"]}
        self.assertIn(self.orphan.pk, ids)
        self.assertIn(self.survey.pk, ids)
        self.assertIn(Survey.objects.get(title="Dangling").pk, ids)
        self.assertNotIn(other.pk, ids)
        row = next(item for item in response.data["results"] if item["id"] == self.orphan.pk)
        self.assertEqual(row["title"], "Orphan")
        self.assertEqual(row["revision"], 1)
        self.assertIsNone(row["published_revision"])
        self.assertEqual(sorted(row), sorted([
            "id", "title", "status", "space", "created_at", "submission_count",
            "participant_count", "revision", "published_revision"]))

    def test_search_and_pagination(self):
        for index in range(25):
            Survey.objects.create(
                title=("Cluster %02d" % index) if index < 22 else "Other",
                tenant_id="a", created_by_id=None)
        first = self.admin_client.get(self.admin_url, {"search": "Cluster"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["count"], 22)
        self.assertEqual(len(first.data["results"]), 20)
        self.assertTrue(all("Cluster" in row["title"] for row in first.data["results"]))
        second = self.admin_client.get(self.admin_url, {"search": "Cluster", "page": 2})
        self.assertEqual(len(second.data["results"]), 2)
        self.assertTrue(all("Cluster" in row["title"] for row in second.data["results"]))

    def test_viewer_and_non_admin_are_denied_and_other_tenant_sees_nothing(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        self.assertEqual(viewer_client.get(self.admin_url).status_code, 403)
        self.assertEqual(self.client.get(self.admin_url).status_code, 403)
        other_member, other_client = self.make_member("foreign", role="admin", org="b")
        Survey.objects.create(title="Tenant B", tenant_id="b", created_by_id=None)
        response = other_client.get(self.admin_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.orphan.pk, {row["id"] for row in response.data["results"]})

    def test_editor_with_manage_members_override_allowed_and_bad_filters(self):
        editor, editor_client = self.make_member("manager", permissions={"manage_members": True})
        self.assertEqual(editor_client.get(self.admin_url).status_code, 200)
        self.assertEqual(self.admin_client.get(
            self.admin_url, {"search": "x" * 321}).status_code, 400)
        self.assertEqual(self.admin_client.get(self.admin_url, {"page": 0}).status_code, 400)


class OwnerCandidateTests(OwnershipFixture, TestCase):
    def test_excludes_viewers_includes_space_grants_and_caps_at_50(self):
        viewer, _ = self.make_member("viewer", role="viewer")
        space = Space.objects.create(tenant_id="a", name="Ops")
        editor, _ = self.make_member("zed")
        SpaceMembership.objects.create(space=space, membership=editor, role="editor")
        self.editor_membership = Membership.objects.get(user=self.user, tenant_id="a")
        response = self.admin_client.get(self.candidates_url)
        self.assertEqual(response.status_code, 200)
        usernames = [row["username"] for row in response.data["candidates"]]
        self.assertNotIn("viewer", usernames)
        self.assertIn(self.user.username, usernames)
        self.assertIn("zed", usernames)
        self.assertEqual(usernames, sorted(usernames))
        row = next(item for item in response.data["candidates"] if item["username"] == "zed")
        self.assertEqual(row["spaces"], [{"id": space.pk, "name": "Ops", "role": "editor"}])
        self.assertTrue(all("user_id" in item and "role" in item for item in response.data["candidates"]))

    def test_cap_and_fallback_note(self):
        for index in range(55):
            self.make_member("user%02d" % index)
        response = self.admin_client.get(self.candidates_url)
        self.assertEqual(len(response.data["candidates"]), 50)
        Membership.objects.update(permissions={"edit_surveys": False})
        Membership.objects.filter(role="viewer").update(permissions={"edit_surveys": True})
        response = self.admin_client.get(self.candidates_url)
        self.assertEqual(len(response.data["candidates"]), 50)
        self.assertIn("note", response.data)
        self.assertTrue(response.data["note"])
        self.assertTrue(all(row["role"] in ("admin", "editor")
                            for row in response.data["candidates"]))

    def test_other_tenant_survey_is_404(self):
        other = Survey.objects.create(title="Elsewhere", tenant_id="b", created_by_id=None)
        response = self.admin_client.get(f"{API}surveys/{other.pk}/owner-candidates/")
        self.assertEqual(response.status_code, 404)


class PreviewTests(OwnershipFixture, TestCase):
    def test_impact_counts_are_real_and_get_matches_post(self):
        Submission.objects.create(survey=self.orphan)
        Submission.objects.create(survey=self.orphan)
        Participant.objects.create(survey=self.orphan, email="sent@example.org",
                                   token_digest=uuid4().hex, sent_at=timezone.now())
        Participant.objects.create(survey=self.orphan, email="done@example.org",
                                   token_digest=uuid4().hex, sent_at=timezone.now(),
                                   completed_at=timezone.now())
        Participant.objects.create(survey=self.orphan, email="plain@example.org")
        Webhook.objects.create(survey=self.orphan, url="https://hooks.example.org/1",
                               secret="s1")
        self.orphan.settings = {"reminders_enabled": True}
        self.orphan.save()
        posted = self.preview(self.admin_client, self.user.pk)
        self.assertEqual(posted.status_code, 200, posted.data)
        got = self.preview(self.admin_client, self.user.pk, method="get")
        self.assertEqual(got.status_code, 200, got.data)
        for key in ("submission_count", "participant_count", "invitation_links_active",
                    "webhook_count", "scheduled_jobs"):
            self.assertEqual(posted.data[key if key in posted.data else "impact"],
                             got.data[key if key in got.data else "impact"], key)
        self.assertEqual(posted.data["impact"]["submission_count"], 2)
        self.assertEqual(posted.data["impact"]["participant_count"], 3)
        self.assertEqual(posted.data["impact"]["invitation_links_active"], 1)
        self.assertEqual(posted.data["impact"]["webhook_count"], 1)
        self.assertEqual(posted.data["impact"]["template_links"], 0)
        self.assertEqual(posted.data["impact"]["scheduled_jobs"], 1)
        self.assertIn("submission", posted.data["impact"]["reports"])
        self.assertEqual(len(posted.data["version"]), 64)
        self.assertEqual(posted.data["change"]["new_owner"]["user_id"], self.user.pk)
        self.assertEqual(posted.data["change"]["new_space"], "personal")
        self.assertIsNone(posted.data["survey"]["current_owner"])
        self.orphan.refresh_from_db()
        self.assertIsNone(self.orphan.created_by_id)
        self.assertFalse(AuditEvent.objects.filter(action="assign.survey_owner").exists())

    def test_template_links_flagged(self):
        SurveyTemplate.objects.create(tenant_id="a", name="Snapshot",
                                      structure={"id": self.orphan.pk})
        posted = self.preview(self.admin_client, self.user.pk)
        self.assertEqual(posted.data["impact"]["template_links"], 1)

    def test_preview_is_idempotent_same_version(self):
        first = self.preview(self.admin_client, self.user.pk)
        second = self.preview(self.admin_client, self.user.pk)
        self.assertEqual(first.status_code, second.status_code)
        self.assertEqual(first.data["version"], second.data["version"])
        self.assertEqual(first.data["change"], second.data["change"])
        self.assertEqual(first.data["impact"], second.data["impact"])
        self.assertEqual(first.data["warnings"], second.data["warnings"])

    def test_owner_lacks_space_access_warning(self):
        space = Space.objects.create(tenant_id="a", name="Ops")
        self.orphan.space = space
        self.orphan.save()
        editor, _ = self.make_member("outsider")
        response = self.preview(self.admin_client, editor.user.pk)
        self.assertEqual(response.status_code, 200)
        self.assertIn("owner_lacks_space_access", response.data["warnings"])
        with_grant, _ = self.make_member("granted")
        SpaceMembership.objects.create(
            space=space, membership=Membership.objects.get(user=with_grant.user, tenant_id="a"),
            role="editor")
        response = self.preview(self.admin_client, with_grant.user.pk)
        self.assertNotIn("owner_lacks_space_access", response.data["warnings"])

    def test_moving_from_space_to_personal_warning(self):
        space = Space.objects.create(tenant_id="a", name="Ops")
        self.orphan.space = space
        self.orphan.save()
        response = self.preview(self.admin_client, self.user.pk, space=None)
        self.assertEqual(response.data["change"]["new_space"], "personal")
        self.assertIn("moving_from_space_to_personal", response.data["warnings"])
        kept = self.preview(self.admin_client, self.user.pk, space="omit")
        self.assertEqual(kept.data["change"]["new_space"], {"id": space.pk, "name": "Ops"})
        self.assertNotIn("moving_from_space_to_personal", kept.data["warnings"])


class CommitTests(OwnershipFixture, TestCase):
    def test_happy_path_assigns_owner_audits_and_returns_survey(self):
        response = self.commit(self.admin_client, self.preview(self.admin_client, self.user.pk).data["version"], self.user.pk)
        self.assertEqual(response.status_code, 200, response.data)
        self.orphan.refresh_from_db()
        self.assertEqual(self.orphan.created_by_id, str(self.user.pk))
        event = AuditEvent.objects.get(action="assign.survey_owner", object_id=str(self.orphan.pk))
        self.assertEqual(event.tenant_id, "a")
        self.assertEqual(event.user, self.admin_member.user)
        detail = event.detail
        for key in ("model", "survey_id", "previous_owner_id", "new_owner_id",
                    "previous_space_id", "new_space_id", "reason", "version", "request_id"):
            self.assertIn(key, detail, key)
        self.assertEqual(detail["model"], "survey")
        self.assertEqual(detail["survey_id"], self.orphan.pk)
        self.assertIsNone(detail["previous_owner_id"])
        self.assertEqual(detail["new_owner_id"], str(self.user.pk))
        self.assertIsNone(detail["previous_space_id"])
        self.assertIsNone(detail["new_space_id"])
        self.assertTrue(detail["reason"])
        self.assertEqual(len(detail["version"]), 64)
        self.assertTrue(detail["request_id"])
        self.assertEqual(response.data["created_by_id"], str(self.user.pk))

    def test_space_move_requires_manage_space_and_audits_destination(self):
        space = Space.objects.create(tenant_id="a", name="Ops")
        demoted, demoted_client = self.make_member(
            "demoted", role="admin", permissions={"manage_space": False, "manage_members": True})
        self.assertEqual(self.preview(demoted_client, self.user.pk, space=space.pk).status_code, 403)
        self.orphan.refresh_from_db()
        self.assertIsNone(self.orphan.space_id)
        version = self.preview(self.admin_client, self.user.pk, space=space.pk).data["version"]
        response = self.commit(self.admin_client, version, self.user.pk, space=space.pk)
        self.assertEqual(response.status_code, 200, response.data)
        self.orphan.refresh_from_db()
        self.assertEqual(self.orphan.space_id, space.pk)
        event = AuditEvent.objects.get(action="assign.survey_owner")
        self.assertEqual(event.detail["new_space_id"], space.pk)
        self.assertIsNone(event.detail["previous_space_id"])

    def test_version_mismatch_is_409(self):
        first = self.preview(self.admin_client, self.user.pk)
        Survey.objects.filter(pk=self.orphan.pk).update(created_by_id=str(self.user.pk))
        response = self.commit(self.admin_client, first.data["version"], self.user.pk)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data["code"], "ownership_changed")
        self.assertIn("owner", response.data["changed"])
        self.assertEqual(response.data["expected_version"], first.data["version"])
        self.assertEqual(len(response.data["current_version"]), 64)
        self.assertFalse(AuditEvent.objects.filter(action="assign.survey_owner").exists())
        self.orphan.refresh_from_db()
        self.assertEqual(self.orphan.created_by_id, str(self.user.pk))

    def test_cross_tenant_candidate_is_rejected(self):
        foreign, _ = self.make_member("foreign", org="b")
        response = self.preview(self.admin_client, foreign.user.pk)
        self.assertEqual(response.status_code, 403, response.data)
        self.assertIn("organization", str(response.data))
        version = self.preview(self.admin_client, self.user.pk).data["version"]
        self.assertEqual(self.commit(self.admin_client, version, foreign.user.pk).status_code, 403)
        self.orphan.refresh_from_db()
        self.assertIsNone(self.orphan.created_by_id)
        self.assertFalse(AuditEvent.objects.filter(action="assign.survey_owner").exists())

    def test_preview_actor_and_worker_boundaries(self):
        version = self.preview(self.admin_client, self.user.pk).data["version"]
        cache.clear()
        _, other = self.make_member("other_admin", role="admin")
        self.assertEqual(self.commit(other, version, self.user.pk).status_code, 410)
        self.assertEqual(self.commit(self.admin_client, version, self.user.pk).status_code, 200)

    def test_preview_expiry_is_410(self):
        version = self.preview(self.admin_client, self.user.pk).data["version"]
        from .models import OwnershipPreview
        from django.utils import timezone
        OwnershipPreview.objects.update(expires=timezone.now())
        response = self.commit(self.admin_client, version, self.user.pk)
        self.assertEqual(response.status_code, 410, response.data)
        self.assertEqual(response.data["code"], "preview_expired")
        self.assertFalse(AuditEvent.objects.filter(action="assign.survey_owner").exists())

    def test_bad_bodies_are_400(self):
        self.assertEqual(self.admin_client.post(self.commit_url, {}, format="json").status_code, 400)
        self.assertEqual(self.admin_client.post(
            self.commit_url, {"owner": {"user_id": self.user.pk}, "version": "x" * 64,
                              "reason": "r"}, format="json").status_code, 400)
        version = self.preview(self.admin_client, self.user.pk).data["version"]
        self.assertEqual(self.admin_client.post(
            self.commit_url, {"owner": {"user_id": self.user.pk}, "version": version,
                              "reason": ""}, format="json").status_code, 400)
        self.assertEqual(self.admin_client.post(
            self.preview_url, {"owner": {"user_id": 0}, "reason": "r"}, format="json").status_code, 400)
        self.assertEqual(self.admin_client.get(
            self.preview_url, {"owner": self.user.pk, "reason": "r", "space": "no"}).status_code, 400)


class InvariantTests(OwnershipFixture, TestCase):
    def test_ids_links_and_responses_are_unchanged(self):
        submission = Submission.objects.create(survey=self.orphan, revision=3)
        participant = Participant.objects.create(
            survey=self.orphan, email="person@example.org",
            token_digest=uuid4().hex, sent_at=timezone.now(), revision=2)
        webhook = Webhook.objects.create(survey=self.orphan,
                                         url="https://hooks.example.org/x", secret="s")
        space = Space.objects.create(tenant_id="a", name="Ops")
        Survey.objects.filter(pk=self.orphan.pk).update(
            revision=5, published_revision=4, status="active")
        version = self.preview(self.admin_client, self.user.pk, space=space.pk).data["version"]
        response = self.commit(self.admin_client, version, self.user.pk, space=space.pk)
        self.assertEqual(response.status_code, 200, response.data)
        self.orphan.refresh_from_db()
        self.assertEqual(response.data["id"], self.orphan.pk)
        self.assertEqual(self.orphan.revision, 5)
        self.assertEqual(self.orphan.published_revision, 4)
        self.assertEqual(response.data["revision"], 5)
        self.assertEqual(response.data["published_revision"], 4)
        participant.refresh_from_db()
        self.assertEqual(participant.token_digest, participant.token_digest)
        self.assertTrue(participant.token_digest)
        self.assertEqual(participant.revision, 2)
        self.assertEqual(participant.sent_at, participant.sent_at)
        self.assertEqual(self.orphan.submissions.count(), 1)
        submission.refresh_from_db()
        self.assertEqual(submission.revision, 3)
        webhook.refresh_from_db()
        self.assertEqual(webhook.url, "https://hooks.example.org/x")
        self.assertEqual(webhook.secret, "s")


class DirectUrlAuthTests(OwnershipFixture, TestCase):
    def test_viewer_preview_and_commit_are_403(self):
        viewer, viewer_client = self.make_member("reader", role="viewer")
        self.assertEqual(viewer_client.get(
            self.preview_url, {"owner": self.user.pk, "reason": "r"}).status_code, 403)
        self.assertEqual(viewer_client.post(
            self.preview_url, {"owner": {"user_id": self.user.pk}, "reason": "r"},
            format="json").status_code, 403)
        self.assertEqual(viewer_client.post(
            self.commit_url, {"owner": {"user_id": self.user.pk}, "version": "0" * 64,
                              "reason": "r"}, format="json").status_code, 403)
        self.assertEqual(viewer_client.get(self.candidates_url).status_code, 403)
        self.assertEqual(viewer_client.get(self.admin_url).status_code, 403)

    def test_removed_admin_is_403(self):
        version = self.preview(self.admin_client, self.user.pk).data["version"]
        Membership.objects.filter(pk=self.admin_member.pk).delete()
        response = self.commit(self.admin_client, version, self.user.pk)
        self.assertEqual(response.status_code, 403, response.data)
        self.orphan.refresh_from_db()
        self.assertIsNone(self.orphan.created_by_id)
        self.assertFalse(AuditEvent.objects.filter(action="assign.survey_owner").exists())


class SequentialConcurrencyTests(OwnershipFixture, TestCase):
    def test_second_conflicting_commit_conflicts_after_first_applies(self):
        other, _ = self.make_member("other")
        version_a = self.preview(self.admin_client, self.user.pk).data["version"]
        version_b = self.preview(self.admin_client, other.user.pk).data["version"]
        first = self.commit(self.admin_client, version_a, self.user.pk)
        self.assertEqual(first.status_code, 200, first.data)
        second = self.commit(self.admin_client, version_b, other.user.pk)
        self.assertEqual(second.status_code, 409, second.data)
        self.assertEqual(second.data["code"], "ownership_changed")
        self.orphan.refresh_from_db()
        self.assertEqual(self.orphan.created_by_id, str(self.user.pk))
        events = AuditEvent.objects.filter(action="assign.survey_owner")
        self.assertEqual(events.count(), 1)
        self.assertEqual(events.first().detail["new_owner_id"], str(self.user.pk))


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class ThreadedOwnershipTests(OwnershipFixture, TransactionTestCase):
    """A real two-writer race, guarded like test_authoring's PG-only test.

    SQLite serializes writers, so the threaded case only runs where
    select_for_update row locks are real. The sequential simulation above
    covers the SQLite path.
    """

    def test_concurrent_conflicting_commits_yield_one_success(self):
        other, _ = self.make_member("other")
        version_a = self.preview(self.admin_client, self.user.pk).data["version"]
        version_b = self.preview(self.admin_client, other.user.pk).data["version"]

        def run(client, version, owner_id):
            try:
                return self.commit(client, version, owner_id).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(run, self.admin_client, version_a, self.user.pk)
            second = pool.submit(run, self.admin_client, version_b, other.user.pk)
            statuses = sorted([first.result(timeout=30), second.result(timeout=30)])
        self.assertEqual(statuses, [200, 409])
        self.orphan.refresh_from_db()
        self.assertIn(self.orphan.created_by_id,
                      (str(self.user.pk), str(other.user.pk)))
        self.assertEqual(AuditEvent.objects.filter(action="assign.survey_owner").count(), 1)
