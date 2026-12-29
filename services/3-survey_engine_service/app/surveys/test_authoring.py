from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep
from unittest import skipUnless

from django.contrib.auth.models import User
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from .models import AuditEvent, Membership, Question, Section, Survey
from .apis.views import SurveyViewSet


class AuthoringFixture:
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("author")
        self.member = Membership.objects.create(user=self.user, tenant_id="a", role="editor")
        self.survey = Survey.objects.create(title="Experience", tenant_id="a", created_by_id=str(self.user.pk))
        self.section = Section.objects.create(survey=self.survey, title="Feedback")
        self.score = Question.objects.create(
            section=self.section, question_type="nps", question_text="Recommend?"
        )
        self.url = f"/api/v1/survey/surveys/{self.survey.pk}/"
        self.client = self.api_client()

    def api_client(self):
        client = APIClient()
        client.force_authenticate(self.user)
        return client

    def append(self, *questions, section=None):
        return self.client.post(
            self.url + "bulk-questions/",
            {"section": section or self.section.pk, "questions": list(questions)},
            format="json",
        )


class RichAuthoringTests(AuthoringFixture, TestCase):
    def test_sanitized_html_and_plain_references_follow_duplicate(self):
        ref = "{{%s}}" % self.score.pk
        response = self.append({
            "question_text": "Why " + ref,
            "question_html": (
                '<h3 onclick="alert(1)" style="color:red;position:fixed">Why '
                + ref + '</h3><script>alert(1)</script><a href="javascript:alert(1)">link</a>'
            ),
        })
        self.assertEqual(response.status_code, 201, response.data)
        html = self.section.questions.exclude(pk=self.score.pk).get().question_html
        self.assertIn("color:red", html)
        for unsafe in ("onclick", "<script", "javascript:", "position"):
            self.assertNotIn(unsafe, html)
        copy = self.client.post(self.url + "duplicate/", {}, format="json")
        self.assertEqual(copy.status_code, 201, copy.data)
        first, second = copy.data["sections"][0]["questions"]
        new_ref = "{{%s}}" % first["id"]
        self.assertNotEqual(ref, new_ref)
        self.assertEqual(second["question_text"], "Why " + new_ref)
        self.assertEqual(second["question_html"], html.replace(ref, new_ref))

    def test_invalid_reference_rolls_back_entire_batch(self):
        response = self.append(
            {"question_text": "First"},
            {"question_text": "Second", "question_html": "<p>{{0}}</p>"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(list(self.section.questions.all()), [self.score])
        self.assertFalse(AuditEvent.objects.filter(action="bulk_questions.survey").exists())

    def test_foreign_section_viewer_and_published_writes_are_rejected(self):
        other = Survey.objects.create(title="Foreign", tenant_id="b")
        foreign = Section.objects.create(survey=other, title="Private")
        item = {"question_text": "Private?"}
        self.assertEqual(self.append(item, section=foreign.pk).status_code, 400)
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.append(item).status_code, 403)
        self.member.role = "editor"
        self.member.save()
        self.survey.status = "active"
        self.survey.save()
        self.assertEqual(self.append(item).status_code, 400)
        self.assertEqual(list(Question.objects.all()), [self.score])


@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
class ConcurrentAuthoringTests(AuthoringFixture, TransactionTestCase):
    def test_delete_waits_for_append_before_collecting_children(self):
        worker_pid = Queue()

        def delete():
            try:
                # Dispatch directly to keep the worker connection and PID stable.
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '15s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    worker_pid.put(cursor.fetchone()[0])
                request = APIRequestFactory().delete(self.url)
                force_authenticate(request, user=self.user)
                view = SurveyViewSet.as_view({"delete": "destroy"})
                return view(request, pk=str(self.survey.pk)).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                result = self.append(*[{"question_text": str(i)} for i in range(30)])
                self.assertEqual(result.status_code, 201, result.data)
                pending = pool.submit(delete)
                pid = worker_pid.get(timeout=5)
                # Commit only after the second connection actually waits on this transaction.
                deadline = monotonic() + 8
                with connection.cursor() as cursor:
                    while monotonic() < deadline:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                        if cursor.fetchone()[0]:
                            break
                        if pending.done():
                            self.fail(f"Delete did not wait: {pending.result()}")
                        sleep(0.02)
                    else:
                        self.fail("Delete never reached the survey lock")
            self.assertEqual(pending.result(timeout=10), 204)
        self.assertFalse(Survey.objects.filter(pk=self.survey.pk).exists())
        self.assertFalse(Section.objects.filter(pk=self.section.pk).exists())
        self.assertFalse(Question.objects.filter(section_id=self.section.pk).exists())
