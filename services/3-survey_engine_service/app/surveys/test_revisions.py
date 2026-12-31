import uuid

from django.test import TestCase, override_settings

from .models import Question, Submission, Survey, SurveyRevision
from .test_authoring import AuthoringFixture


class RevisionTests(AuthoringFixture, TestCase):
    def patch_survey(self, data, **extra):
        return self.client.patch(self.url, data, format="json", **extra)

    def test_revision_increments_on_structural_mutations(self):
        self.assertEqual(self.client.get(self.url).data["revision"], 1)
        self.assertEqual(self.client.patch(f"/api/v1/survey/sections/{self.section.pk}/", {"title": "Renamed"}, format="json").status_code, 200)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 2)
        created = self.client.post("/api/v1/survey/questions/", {
            "section": self.section.pk, "question_text": "Extra", "question_type": "text",
        }, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(self.append({"question_text": "Bulk"}).status_code, 201)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 4)
        self.assertEqual(self.client.delete(f"/api/v1/survey/questions/{created.data['id']}/").status_code, 204)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 5)
        self.assertEqual(self.patch_survey({"title": "Updated"}).status_code, 200)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 6)
        self.assertEqual(self.client.get(self.url).data["revision"], 6)

    def test_stale_write_returns_structured_conflict(self):
        self.assertEqual(self.patch_survey({"title": "First"}, HTTP_IF_MATCH='"1"').status_code, 200)
        stale = self.patch_survey({"title": "Stale"}, HTTP_IF_MATCH='"1"')
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual(stale.data, {
            "code": "revision_conflict",
            "detail": "The survey changed since it was loaded.",
            "expected": 1,
            "current": 2,
            "published_revision": None,
        })
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.title, "First")
        body_stale = self.patch_survey({"title": "Stale", "expected_revision": 1})
        self.assertEqual(body_stale.status_code, 409)
        self.assertEqual(body_stale.data["code"], "revision_conflict")
        self.assertEqual(self.patch_survey({"title": "Second", "expected_revision": 2}).status_code, 200)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.title, "Second")
        self.assertEqual(self.survey.revision, 3)

    def test_second_editor_with_old_revision_conflicts(self):
        loaded = self.client.get(self.url).data["revision"]
        first = self.client.patch(f"/api/v1/survey/questions/{self.score.pk}/", {
            "question_text": "Recommend us?", "expected_revision": loaded,
        }, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        second = self.client.patch(f"/api/v1/survey/questions/{self.score.pk}/", {
            "question_text": "Recommend?", "expected_revision": loaded,
        }, format="json")
        self.assertEqual(second.status_code, 409, second.data)
        self.assertEqual(second.data["expected"], loaded)
        self.assertEqual(second.data["current"], loaded + 1)
        self.score.refresh_from_db()
        self.assertEqual(self.score.question_text, "Recommend us?")
        question = self.client.delete(f"/api/v1/survey/questions/{self.score.pk}/", HTTP_IF_MATCH='"1"')
        self.assertEqual(question.status_code, 409)
        self.assertTrue(Question.objects.filter(pk=self.score.pk).exists())

    def test_publish_snapshots_revision_and_submissions_record_it(self):
        self.score.validation_rules = {"min": 0, "max": 10}
        self.score.save()
        published = self.client.post(self.url + "publish/", HTTP_IF_MATCH='"1"')
        self.assertEqual(published.status_code, 200, published.data)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.status, "active")
        self.assertEqual(self.survey.revision, 1)
        self.assertEqual(self.survey.published_revision, 1)
        self.assertEqual(published.data["published_revision"], 1)
        revision = SurveyRevision.objects.get(survey=self.survey, number=1)
        self.assertTrue(revision.published)
        self.assertEqual(revision.created_by_id, str(self.user.pk))
        self.assertEqual(revision.snapshot["title"], self.survey.title)
        self.assertEqual(revision.snapshot["sections"][0]["questions"][0]["question_text"], self.score.question_text)
        self.assertEqual(revision.snapshot["sections"][0]["questions"][0]["validation_rules"], {"min": 0, "max": 10})
        listing = self.client.get(self.url + "revisions/")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data[0]["number"], 1)
        self.assertTrue(listing.data[0]["published"])
        self.assertTrue(listing.data[0]["is_current"])
        self.client.force_authenticate(None)
        submitted = self.client.post(f"/api/v1/survey/public/surveys/{self.survey.pk}/submit/", {
            "response_id": str(uuid.uuid4()), "answers": [{"question": self.score.pk, "value": 9}],
        }, format="json")
        self.assertEqual(submitted.status_code, 201, submitted.data)
        self.assertEqual(Submission.objects.get(pk=submitted.data["id"]).revision, 1)

    def test_restore_from_published_revision_creates_remapped_draft(self):
        dependent = Question.objects.create(
            section=self.section, question_type="text", order=1,
            question_text="Why {{%s}}" % self.score.pk,
            question_html="<p>Why {{%s}}</p>" % self.score.pk,
            validation_rules={"display_if": {"question": self.score.pk, "operator": "equals", "value": 9}},
        )
        self.score.validation_rules = {"jump_to": {"9": dependent.pk}}
        self.score.save()
        published = self.client.post(self.url + "publish/")
        self.assertEqual(published.status_code, 200, published.data)
        restored = self.client.post(self.url + "revisions/1/restore/", HTTP_IF_MATCH='"1"')
        self.assertEqual(restored.status_code, 201, restored.data)
        copy = Survey.objects.get(pk=restored.data["id"])
        self.assertNotEqual(copy.pk, self.survey.pk)
        self.assertEqual(copy.status, "draft")
        self.assertEqual(copy.revision, 1)
        self.assertEqual(copy.created_by_id, str(self.user.pk))
        self.assertEqual(copy.tenant_id, "a")
        self.assertEqual(copy.title, self.survey.title)
        questions = list(copy.sections.get().questions.order_by("order"))
        self.assertEqual([q.question_text for q in questions][0], "Recommend?")
        new_score, new_dependent = questions
        self.assertNotIn(new_score.pk, (self.score.pk,))
        self.assertNotIn(new_dependent.pk, (dependent.pk,))
        self.assertEqual(new_dependent.question_text, "Why {{%s}}" % new_score.pk)
        self.assertEqual(new_dependent.question_html, "<p>Why {{%s}}</p>" % new_score.pk)
        self.assertEqual(new_dependent.validation_rules["display_if"]["question"], new_score.pk)
        self.assertEqual(new_score.validation_rules["jump_to"]["9"], new_dependent.pk)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.status, "active")
        self.assertEqual(list(self.section.questions.order_by("order")), [self.score, dependent])
        self.assertEqual(dependent.validation_rules["display_if"]["question"], self.score.pk)
        self.assertEqual(SurveyRevision.objects.filter(survey=self.survey).count(), 1)
        self.assertEqual(self.client.post(self.url + "revisions/1/draft/").status_code, 201)

    def test_viewer_can_read_but_cannot_restore(self):
        self.assertEqual(self.client.post(self.url + "publish/").status_code, 200)
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.client.get(self.url + "revisions/").status_code, 200)
        self.assertEqual(self.client.post(self.url + "revisions/1/restore/").status_code, 403)
        self.assertEqual(Survey.objects.count(), 1)

    @override_settings(SURVEY_WEB_URL="https://surveys.example.org/")
    def test_invitations_bind_once_at_or_after_publication(self):
        def invite(email):
            res = self.client.post("/api/v1/survey/participants/", {
                "survey": self.survey.pk, "email": email, "revision": 99,
            }, format="json")
            self.assertEqual(res.status_code, 201, res.data)
            return self.survey.participants.get(pk=res.data['id'])
        def raw_token(person):
            # Personal links are secrets: the raw token only comes back once,
            # here through the rotation endpoint.
            res = self.client.post(f"/api/v1/survey/participants/{person.pk}/rotate/", {}, format="json")
            self.assertEqual(res.status_code, 200, res.data)
            return res.data["link"].split("token=")[1]
        first = invite('first@example.org')
        self.assertIsNone(first.revision)
        self.assertEqual(self.client.post(self.url + 'publish/').status_code, 200)
        first.refresh_from_db()
        second = invite('second@example.org')
        self.assertEqual((first.revision, second.revision), (1, 1))
        url = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        token = raw_token(first)
        self.assertEqual(self.client.get(url, {'token': token}).status_code, 200)
        self.survey.participants.filter(pk=first.pk).update(revision=2)
        self.assertEqual(self.client.get(url, {'token': token}).status_code, 400)
        self.assertEqual(self.client.get(url, {'token': raw_token(second)}).status_code, 200)

    def test_reports_and_exports_filter_submission_revision(self):
        first = Submission.objects.create(survey=self.survey, revision=1, response_id=uuid.uuid4())
        Submission.objects.create(survey=self.survey, revision=2, response_id=uuid.uuid4())
        Submission.objects.create(survey=self.survey, revision=2, response_id=uuid.uuid4())
        data = self.client.get(self.url + 'analytics/?revision=1').data
        self.assertEqual(data['available_revisions'], [2, 1])
        self.assertEqual((data['revision'], data['total_responses']), (1, 1))
        self.assertEqual(self.client.get(self.url + 'funnel/?revision=2').data['completed'], 2)
        self.assertEqual(self.client.get(self.url + 'analytics/?revision=-1').status_code, 400)
        self.assertEqual(self.client.get(self.url + 'analytics/?revision=3').data['total_responses'], 0)
        csv = self.client.get(self.url + 'export/?format=csv&revision=1').content.decode('utf-8-sig')
        self.assertEqual([line.split(',')[0] for line in csv.splitlines()[1:]], [str(first.pk)])

    def test_draft_baseline_compares_local_ids_and_remains_immutable(self):
        self.assertEqual(self.client.post(self.url + "publish/").status_code, 200)
        draft = self.client.post(self.url + "revisions/1/draft/").data
        url = f"/api/v1/survey/surveys/{draft['id']}/revisions/0/diff/"
        self.assertEqual(self.client.get(url).data, [])
        q = Question.objects.get(section__survey_id=draft["id"])
        q.question_text = "Changed"
        q.options = ["A", "B"]
        q.order += 1
        q.is_required = not q.is_required
        q.save()
        changes = self.client.get(url).data
        self.assertEqual({row['field'] for row in changes}, {'text', 'options', 'order', 'logic'})
        self.assertEqual(changes[0]['before']['question_text'], self.score.question_text)
        self.assertEqual(self.client.get(self.url + "revisions/1/diff/").data, [])
        self.assertEqual(self.client.get(self.url + "revisions/0/diff/").status_code, 404)
        q.delete()
        self.assertEqual(self.client.get(url).data[0]['field'], 'removed')

    def test_legacy_requests_without_revision_token_still_work(self):
        self.assertEqual(self.append({"question_text": "Legacy"}).status_code, 201)
        self.assertEqual(self.patch_survey({"title": "Legacy title"}).status_code, 200)
        self.assertEqual(self.client.patch(f"/api/v1/survey/questions/{self.score.pk}/", {"question_text": "Old client"}, format="json").status_code, 200)
        self.assertEqual(self.client.post(self.url + "publish/").status_code, 200)
        self.assertEqual(self.client.post(self.url + "close/").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/v1/survey/questions/{self.score.pk}/").status_code, 400)
