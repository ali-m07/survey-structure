import csv
import io
import uuid

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Answer, Membership, Participant, Question, SavedReportView, Space, SpaceMembership, Submission
from .services import reports as report_rules
from .test_authoring import AuthoringFixture


class ResponseExplorerTests(AuthoringFixture, TestCase):
    """Issue #16: response explorer, shared filter contract, cross-tabs, saved views."""

    api = "/api/v1/survey/"

    def setUp(self):
        super().setUp()
        cache.clear()
        self.public = APIClient()
        self.choice = self.make_question(
            "single_choice", "Favourite fruit", options=["Apple", "Banana", "Cherry"],
        )
        self.multi = self.make_question(
            "multiple_choice", "Tools used", options=["Excel", "Python", "R"],
        )
        self.rating = self.make_question(
            "rating", "How satisfied?", {"min": 1, "max": 5},
        )
        self.free = self.make_question("text", "Any comments?")
        self.matrix = self.make_question(
            "matrix", "Rate aspects",
            {"rows": ["Speed", "Support"], "columns": ["Poor", "Good"]},
        )
        self.ranking = self.make_question(
            "ranking", "Rank channels", options=["Email", "Chat", "Phone"],
        )
        self.publish()
        self.ids = {
            name: dict(zip(question["options"], question["option_ids"]))
            for name, question in (("choice", self.choice), ("multi", self.multi), ("ranking", self.ranking))
        }
        self.submissions = {}
        self.seed()

    # -- fixture helpers ----------------------------------------------------
    def make_question(self, kind, text, rules=None, options=None):
        payload = {
            "section": self.section.pk,
            "question_text": text,
            "question_type": kind,
            "validation_rules": rules or {},
        }
        if options is not None:
            payload["options"] = options
        response = self.client.post(self.api + "questions/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def publish(self):
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)

    def submit(self, answers, language="en", token=None):
        data = {"response_id": str(uuid.uuid4()), "answers": answers, "language": language}
        if token:
            data["token"] = token
        response = self.public.post(
            f"{self.api}public/surveys/{self.survey.pk}/submit/", data, format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def seed(self):
        # Fruit totals: Apple 4, Banana 4, Cherry 2 (so small cells stay suppressed).
        # Rating totals: 5->2, 4->3, 3->2, 2->2, 1->1. Languages: en 5, fa 3, fr 2.
        combos = [
            ("Apple", ["Excel"], 5, "en"),
            ("Apple", ["Excel", "Python"], 4, "en"),
            ("Apple", ["Python"], 3, "fa"),
            ("Apple", ["R"], 2, "fa"),
            ("Banana", ["Excel"], 5, "en"),
            ("Banana", ["Python"], 4, "en"),
            ("Banana", ["R"], 1, "fr"),
            ("Banana", ["Excel", "R"], 2, "fr"),
            ("Cherry", ["Python"], 3, "en"),
            ("Cherry", ["Excel"], 4, "fa"),
        ]
        for index, (fruit, tools, rating, language) in enumerate(combos, start=1):
            answers = [
                {"question": self.choice["id"], "value": fruit},
                {"question": self.multi["id"], "value": tools},
                {"question": self.rating["id"], "value": rating},
                {"question": self.matrix["id"], "value": {"Speed": "Good", "Support": "Poor"}},
                {"question": self.ranking["id"], "value": ["Email", "Chat", "Phone"]},
            ]
            if index % 2:
                answers.append({"question": self.free["id"], "value": f"note {index}"})
            submission_id = self.submit(answers, language=language)
            self.submissions[index] = submission_id
        # Make the first response old so date filters have something to exclude.
        Submission.objects.filter(pk=self.submissions[1]).update(
            submitted_at=timezone.now().replace(year=2024, month=1, day=15),
        )
        self.submissions["old"] = self.submissions[1]

    def get(self, path, params=None):
        return self.client.get(self.url + path, params or {})

    def shared_space(self):
        """Move the survey into a space granted to the caller (owner stays editor)."""
        space = Space.objects.create(tenant_id="a", name="Reports")
        SpaceMembership.objects.create(space=space, membership=self.member, role="admin")
        self.survey.space = space
        self.survey.save(update_fields=["space"])
        return space

    def member_client(self, username, role="editor"):
        user = User.objects.create_user(username)
        membership = Membership.objects.create(user=user, tenant_id="a", role=role)
        if self.survey.space_id:
            SpaceMembership.objects.create(space=self.survey.space, membership=membership, role="admin" if role == "admin" else "editor")
        client = APIClient()
        client.force_authenticate(user)
        return user, client

    # -- pagination and sorting --------------------------------------------
    def test_pagination_and_sorting(self):
        response = self.get("responses/", {"page": 1, "per_page": 4})
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data["count"], 10)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["per_page"], 4)
        self.assertEqual(data["pages"], 3)
        self.assertEqual(len(data["results"]), 4)
        # Default sort is newest first, stable on id.
        times = [row["submitted_at"] for row in data["results"]]
        self.assertEqual(times, sorted(times, reverse=True))

        second = self.get("responses/", {"page": 2, "per_page": 4}).data
        self.assertEqual(second["page"], 2)
        first_ids = {row["id"] for row in data["results"]}
        self.assertFalse(first_ids & {row["id"] for row in second["results"]})

        oldest = self.get("responses/", {"sort": "submitted_at", "order": "asc", "per_page": 1}).data
        self.assertEqual(oldest["results"][0]["id"], self.submissions["old"])

        # per_page bounds and bad sort params.
        self.assertEqual(self.get("responses/", {"per_page": 101}).status_code, 400)
        self.assertEqual(self.get("responses/", {"per_page": 0}).status_code, 400)
        self.assertEqual(self.get("responses/", {"sort": "nope"}).status_code, 400)
        self.assertEqual(self.get("responses/", {"sort": "q.999999"}).status_code, 400)
        self.assertEqual(self.get("responses/", {"order": "sideways"}).status_code, 400)

    def test_sort_by_question_missing_values_last(self):
        # Remove one rating answer so it must sort last in both directions.
        submission_id = self.submissions[10]
        Answer.objects.filter(submission_id=submission_id, question_id=self.rating["id"]).delete()
        asc = self.get("responses/", {"sort": f"q.{self.rating['id']}", "order": "asc", "per_page": 100}).data
        self.assertEqual(asc["results"][-1]["id"], submission_id)
        values = [
            next(answer["value"] for answer in row["answers"] if answer["question_id"] == self.rating["id"])
            for row in asc["results"][:-1]
        ]
        self.assertEqual(values, sorted(values))
        desc = self.get("responses/", {"sort": f"q.{self.rating['id']}", "order": "desc", "per_page": 100}).data
        self.assertEqual(desc["results"][-1]["id"], submission_id)

    def test_choice_sort_uses_readable_labels(self):
        asc = self.get("responses/", {"sort": f"q.{self.choice['id']}", "order": "asc", "per_page": 100}).data
        labels = [
            next(answer["display"] for answer in row["answers"] if answer["question_id"] == self.choice["id"])
            for row in asc["results"]
        ]
        self.assertEqual(labels, sorted(labels))

    # -- filters -----------------------------------------------------------
    def test_date_and_language_filters(self):
        excluded = self.get("responses/", {"start": "2025-01-01"}).data
        self.assertEqual(excluded["count"], 9)
        self.assertNotIn(self.submissions["old"], [row["id"] for row in excluded["results"]])
        persian = self.get("responses/", {"language": "fa"}).data
        self.assertEqual(persian["count"], 3)
        self.assertTrue(all(row["language"] == "fa" for row in persian["results"]))
        self.assertEqual(self.get("responses/", {"language": "de"}).status_code, 400)
        self.assertEqual(self.get("responses/", {"start": "bad"}).status_code, 400)
        self.assertEqual(self.get("responses/", {"start": "2026-01-02", "end": "2026-01-01"}).status_code, 400)

    def test_answer_predicates_labels_option_ids_and_numeric_bounds(self):
        apple_label = self.get("responses/", {"q." + str(self.choice["id"]): "Apple"}).data
        apple_id = self.get("responses/", {"q." + str(self.choice["id"]): self.ids["choice"]["Apple"]}).data
        self.assertEqual(apple_label["count"], 4)
        self.assertEqual(apple_id["count"], 4)

        # OR within the same question.
        either = self.get(
            "responses/",
            [("q." + str(self.choice["id"]), "Apple"), ("q." + str(self.choice["id"]), "Cherry")],
        ).data
        self.assertEqual(either["count"], 6)

        # AND across different questions.
        both = self.get(
            "responses/",
            {"q." + str(self.choice["id"]): "Apple", "q." + str(self.multi["id"]): "Python"},
        ).data
        self.assertEqual(both["count"], 2)

        # Numeric gte/lte.
        high = self.get("responses/", {"q." + str(self.rating["id"]) + "__gte": "4"}).data
        self.assertEqual(high["count"], 5)
        low = self.get("responses/", {"q." + str(self.rating["id"]) + "__lte": "2"}).data
        self.assertEqual(low["count"], 3)
        band = self.get(
            "responses/",
            {"q." + str(self.rating["id"]) + "__gte": "2", "q." + str(self.rating["id"]) + "__lte": "4"},
        ).data
        self.assertEqual(band["count"], 7)

        # Contains and answered/empty.
        contains = self.get("responses/", {"q." + str(self.free["id"]) + "__contains": "note"}).data
        self.assertEqual(contains["count"], 5)
        answered = self.get("responses/", {"q." + str(self.free["id"]) + "__answered": "1"}).data
        self.assertEqual(answered["count"], 5)
        empty = self.get("responses/", {"q." + str(self.free["id"]) + "__empty": "1"}).data
        self.assertEqual(empty["count"], 5)
        self.assertEqual(self.get("responses/", {"q." + str(self.free["id"]) + "__empty": "0"}).data["count"], 5)

        # Matrix matches "row:column".
        matrix = self.get("responses/", {"q." + str(self.matrix["id"]): "Speed:Good"}).data
        self.assertEqual(matrix["count"], 10)

    def test_invalid_filters_return_400(self):
        bad = [
            {"q.999999": "x"},
            {"q.notanid": "x"},
            {"q." + str(self.rating["id"]) + "__gte": "abc"},
            {"q." + str(self.free["id"]) + "__contains": ""},
            {"q." + str(self.free["id"]) + "__bogus": "x"},
            {"participant": "abc"},
            {"start": "2026-13-01"},
        ]
        for params in bad:
            with self.subTest(params=params):
                self.assertEqual(self.get("responses/", params).status_code, 400, params)

    def test_participant_metadata_filter(self):
        person = Participant.objects.create(survey=self.survey, email="person@example.org", token="tok-1")
        submission = Submission.objects.create(survey=self.survey, participant=person)
        Answer.objects.create(submission=submission, question_id=self.choice["id"], answer_value="Apple")
        self.assertEqual(self.get("responses/", {"participant": str(person.pk)}).data["count"], 1)
        self.assertEqual(self.get("responses/", {"participant": "999999"}).data["count"], 0)

    # -- detail and scoping ------------------------------------------------
    def test_detail_endpoint_and_other_tenant_404(self):
        detail = self.get(f"responses/{self.submissions[2]}/")
        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertEqual(detail.data["id"], self.submissions[2])
        # All seven questions, including the unanswered comment.
        self.assertEqual(len(detail.data["answers"]), 7)
        self.assertEqual(self.get("responses/999999/").status_code, 404)

        other_survey = type(self.survey).objects.create(title="Other", tenant_id="b")
        other_section = self.section.__class__.objects.create(survey=other_survey, title="S")
        other_question = Question.objects.create(
            section=other_section, question_type="text", question_text="Q",
        )
        foreign = Submission.objects.create(survey=other_survey)
        Answer.objects.create(submission=foreign, question=other_question, answer_value="x")
        self.assertEqual(self.get(f"responses/{foreign.pk}/").status_code, 404)
        self.assertEqual(self.get("responses/").status_code, 200)
        self.assertNotIn(foreign.pk, [row["id"] for row in self.get("responses/", {"per_page": 100}).data["results"]])

    def test_participant_hidden_from_viewer(self):
        self.shared_space()
        viewer, client = self.member_client("viewer", role="viewer")
        person = Participant.objects.create(survey=self.survey, email="private@example.org", token="tok-2")
        submission = Submission.objects.create(survey=self.survey, participant=person)
        response = client.get(self.url + "responses/", {"per_page": 100})
        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data["results"] if item["id"] == submission.pk)
        self.assertIsNone(row["participant"])
        self.assertIsNone(client.get(self.url + f"responses/{submission.pk}/").data["participant"])
        # The editor (with write access) sees the participant.
        mine = self.get("responses/", {"per_page": 100}).data
        self.assertIsNotNone(next(item for item in mine["results"] if item["id"] == submission.pk)["participant"])

    # -- readable display values -------------------------------------------
    def test_matrix_ranking_and_choice_display_are_readable(self):
        row = next(
            item for item in self.get("responses/", {"per_page": 100}).data["results"]
            if item["id"] == self.submissions[2]
        )
        answers = {answer["question_id"]: answer for answer in row["answers"]}
        self.assertEqual(answers[self.choice["id"]]["display"], "Apple")
        self.assertEqual(answers[self.choice["id"]]["option_ids"], [self.ids["choice"]["Apple"]])
        self.assertEqual(answers[self.multi["id"]]["display"], "Excel, Python")
        self.assertEqual(
            answers[self.multi["id"]]["option_ids"],
            [self.ids["multi"]["Excel"], self.ids["multi"]["Python"]],
        )
        self.assertEqual(answers[self.matrix["id"]]["display"], "Speed: Good; Support: Poor")
        self.assertEqual(answers[self.ranking["id"]]["display"], "Email > Chat > Phone")
        self.assertFalse(answers[self.choice["id"]]["is_empty"])
        self.assertTrue(answers[self.free["id"]]["is_empty"])

    # -- reconciliation across analytics, explorer and export --------------
    def test_filters_reconcile_analytics_explorer_and_export(self):
        params = {"language": "en", "q." + str(self.choice["id"]): "Apple"}
        explorer = self.get("responses/", params).data
        self.assertEqual(explorer["count"], 2)
        analytics = self.get("analytics/", params).data
        self.assertEqual(analytics["total_responses"], 2)
        choice_item = next(item for item in analytics["questions"] if item["id"] == self.choice["id"])
        self.assertEqual(choice_item["count"], 2)
        self.assertEqual(choice_item["distribution"], {"Apple": 2})
        export = self.get("responses/export/", {"format": "csv", **params})
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export.content.startswith(bytes([239, 187, 191])))
        rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows) - 1, explorer["count"])
        header = rows[0]
        self.assertEqual(header[:2], ["response_id", "submitted_at"])
        choice_column = header.index(f"{self.choice['id']}: {self.choice['question_text']}")
        self.assertTrue(all(row[choice_column] == "Apple" for row in rows[1:]))
        # Same columns as the legacy export.
        legacy = self.client.get(self.url + "export/", {"format": "csv", **params})
        self.assertEqual(legacy.status_code, 200)
        legacy_rows = list(csv.reader(io.StringIO(legacy.content.decode("utf-8-sig"))))
        self.assertEqual(legacy_rows[0], header)
        self.assertEqual(len(legacy_rows) - 1, explorer["count"])
        self.assertEqual(self.get("responses/export/", {"format": "xlsx"}).status_code, 400)

    def test_csv_export_guards_formula_injection(self):
        submission_id = self.submit(
            [{"question": self.choice["id"], "value": "Apple"},
             {"question": self.free["id"], "value": "=cmd|' /C calc'!A0"}],
        )
        response = self.get("responses/export/", {"format": "csv"})
        self.assertEqual(response.status_code, 200)
        text = response.content.decode("utf-8-sig")
        self.assertIn("'=cmd", text)
        self.assertIn(str(submission_id), text)

    # -- cross-tab ---------------------------------------------------------
    def test_cross_tab_counts_denominators_and_suppression(self):
        response = self.get("cross-tab/", {"row": self.choice["id"], "col": self.rating["id"]})
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data["row_question"]["id"], self.choice["id"])
        self.assertEqual(data["col_question"]["id"], self.rating["id"])
        self.assertEqual(data["total_responses"], 10)
        self.assertEqual(data["denominators"], {
            "responses": 10, "answered_row": 10, "answered_col": 10, "answered_both": 10,
        })
        self.assertEqual(data["minimum_sample_size"], 5)
        self.assertTrue(data["suppressed"])
        cells = {(cell["row_label"], cell["col_label"]): cell for cell in data["cells"]}
        # Every cell is under the suppression threshold (max cell is 2).
        self.assertTrue(all(cell["suppressed"] for cell in data["cells"]))
        self.assertIsNone(cells[("Apple", "5")]["count"])
        self.assertIsNone(cells[("Apple", "5")]["row_pct"])
        self.assertEqual(data["row_totals"]["Apple"], 4)
        self.assertEqual(data["row_totals"]["Banana"], 4)
        self.assertEqual(data["row_totals"]["Cherry"], 2)
        self.assertEqual(data["col_totals"]["5"], 2)
        self.assertEqual(data["col_totals"]["4"], 3)

    def test_cross_tab_cell_meeting_threshold_is_reported(self):
        # Add four more Apple/5 responses so the cell reaches the minimum of 5.
        for _ in range(4):
            self.submit([
                {"question": self.choice["id"], "value": "Apple"},
                {"question": self.multi["id"], "value": ["Excel"]},
                {"question": self.rating["id"], "value": 5},
                {"question": self.matrix["id"], "value": {"Speed": "Good", "Support": "Poor"}},
                {"question": self.ranking["id"], "value": ["Email", "Chat", "Phone"]},
            ])
        data = self.get("cross-tab/", {"row": self.choice["id"], "col": self.rating["id"]}).data
        cells = {(cell["row_label"], cell["col_label"]): cell for cell in data["cells"]}
        apple5 = cells[("Apple", "5")]
        self.assertEqual(apple5["count"], 5)
        self.assertFalse(apple5["suppressed"])
        self.assertEqual(apple5["row_pct"], 62.5)  # 5 of 8 Apple responses
        self.assertEqual(apple5["col_pct"], 83.33)  # 5 of 6 rating-5 responses
        self.assertTrue(cells[("Cherry", "4")]["suppressed"])

    def test_cross_tab_multi_choice_counts_each_selection_and_missing_answers(self):
        # Multi-choice counts per selection: Excel 5, Python 4, R 3 (selections > responses).
        multi = self.get("cross-tab/", {"row": self.multi["id"], "col": self.choice["id"]}).data
        self.assertEqual(multi["denominators"]["answered_row"], 10)
        self.assertEqual(multi["row_totals"], {"Excel": 5, "Python": 4, "R": 3})
        self.assertEqual(multi["col_totals"], {"Apple": 4, "Banana": 4, "Cherry": 2})

        # Drop two answers so missing values show in denominators but not cell counts.
        Answer.objects.filter(
            submission_id__in=[self.submissions[2], self.submissions[3]],
            question_id=self.choice["id"],
        ).delete()
        missing = self.get("cross-tab/", {"row": self.choice["id"], "col": self.rating["id"]}).data
        self.assertEqual(missing["total_responses"], 10)
        self.assertEqual(missing["denominators"]["answered_row"], 8)
        self.assertEqual(missing["denominators"]["answered_col"], 10)
        self.assertEqual(missing["denominators"]["answered_both"], 8)
        self.assertEqual(missing["row_totals"]["Apple"], 2)

    def test_cross_tab_validation(self):
        for params in (
            {"row": self.choice["id"]},
            {"row": self.choice["id"], "col": self.choice["id"]},
            {"row": self.choice["id"], "col": 999999},
            {"row": self.choice["id"], "col": self.matrix["id"]},
            {"row": self.choice["id"], "col": self.free["id"]},
            {"row": "abc", "col": self.rating["id"]},
        ):
            with self.subTest(params=params):
                self.assertEqual(self.get("cross-tab/", params).status_code, 400, params)

    def test_cross_tab_respects_filters(self):
        data = self.get(
            "cross-tab/",
            {"row": self.choice["id"], "col": self.rating["id"], "language": "fa"},
        ).data
        self.assertEqual(data["total_responses"], 3)
        self.assertEqual(data["denominators"]["responses"], 3)
        self.assertEqual(data["row_totals"], {"Apple": 2, "Banana": 0, "Cherry": 1})

    # -- saved views -------------------------------------------------------
    def test_saved_views_crud_duplicate_and_permissions(self):
        url = self.url + "views/"
        created = self.client.post(
            url,
            {"name": "Apple fans", "filters": {"language": "en", "q." + str(self.choice["id"]): "Apple"},
             "columns": ["submitted_at"]},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["name"], "Apple fans")
        self.assertEqual(created.data["created_by_id"], str(self.user.pk))
        self.assertFalse(created.data["shared"])
        self.assertEqual(created.data["filters"]["language"], "en")
        self.assertEqual(created.data["filters"]["predicates"][0]["question_id"], self.choice["id"])
        self.assertEqual(created.data["columns"], ["submitted_at"])
        view_id = created.data["id"]

        duplicate = self.client.post(url, {"name": "Apple fans", "filters": {}}, format="json")
        self.assertIn(duplicate.status_code, (400, 409))

        invalid = self.client.post(url, {"name": "Bad", "filters": {"q.999999": "x"}}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.post(url, {"name": "", "filters": {}}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"name": "Bad", "filters": {}, "shared": "yes"}, format="json").status_code, 400)
        self.assertEqual(self.client.post(url, {"name": "Bad", "filters": {}, "columns": "nope"}, format="json").status_code, 400)

        listed = self.client.get(url)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([row["name"] for row in listed.data], ["Apple fans"])

        patched = self.client.patch(f"{self.api}views/{view_id}/", {"shared": True, "name": "Renamed"}, format="json")
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["name"], "Renamed")
        self.assertTrue(patched.data["shared"])
        self.assertEqual(self.client.get(f"{self.api}views/{view_id}/").status_code, 200)

        # A viewer can list but cannot create, patch or delete.
        self.shared_space()
        _, client = self.member_client("reader", role="viewer")
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.post(url, {"name": "Nope", "filters": {}}, format="json").status_code, 403)
        self.assertEqual(client.patch(f"{self.api}views/{view_id}/", {"name": "Nope"}, format="json").status_code, 403)
        self.assertEqual(client.delete(f"{self.api}views/{view_id}/").status_code, 403)

        # Another editor cannot change or delete someone else's view.
        _, other = self.member_client("colleague")
        self.assertEqual(other.patch(f"{self.api}views/{view_id}/", {"name": "Hijack"}, format="json").status_code, 403)
        self.assertEqual(other.delete(f"{self.api}views/{view_id}/").status_code, 403)
        # ...but can see it once it is shared.
        self.assertIn(view_id, [row["id"] for row in other.get(url).data])
        # ...and an admin can change it.
        _, boss = self.member_client("boss", role="admin")
        self.assertEqual(boss.patch(f"{self.api}views/{view_id}/", {"name": "Admin edit"}, format="json").status_code, 200)

        # Deleting as the owner works.
        self.assertEqual(self.client.delete(f"{self.api}views/{view_id}/").status_code, 204)
        self.assertFalse(SavedReportView.objects.filter(pk=view_id).exists())

    def test_private_view_visibility_and_tenant_isolation(self):
        url = self.url + "views/"
        private = self.client.post(url, {"name": "Mine", "filters": {}, "shared": False}, format="json").data
        shared = self.client.post(url, {"name": "Shared", "filters": {}, "shared": True}, format="json").data

        self.shared_space()
        _, other = self.member_client("colleague")
        visible = [row["id"] for row in other.get(url).data]
        self.assertNotIn(private["id"], visible)
        self.assertIn(shared["id"], visible)
        self.assertEqual(other.get(f"{self.api}views/{private['id']}/").status_code, 404)
        self.assertEqual(other.get(f"{self.api}views/{shared['id']}/").status_code, 200)

        # Tenant admin sees private views too.
        _, boss = self.member_client("boss", role="admin")
        self.assertIn(private["id"], [row["id"] for row in boss.get(url).data])
        self.assertEqual(boss.get(f"{self.api}views/{private['id']}/").status_code, 200)

        # Another tenant gets 404 for the view detail and cannot list it.
        outsider = User.objects.create_user("outsider")
        Membership.objects.create(user=outsider, tenant_id="b", role="admin")
        foreign = APIClient()
        foreign.force_authenticate(outsider)
        self.assertEqual(foreign.get(f"{self.api}views/{private['id']}/").status_code, 404)
        self.assertEqual(foreign.delete(f"{self.api}views/{private['id']}/").status_code, 404)
        self.assertEqual(foreign.get(url).status_code, 404)

    def test_saved_view_replays_into_explorer_filters(self):
        created = self.client.post(
            self.url + "views/",
            {"name": "Fa only", "filters": {"language": "fa", "q." + str(self.rating["id"]) + "__gte": "3"}},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        stored = created.data["filters"]
        # Rebuild query params from the stored normalized dict and confirm they parse identically.
        params = {"language": stored["language"]}
        for predicate in stored["predicates"]:
            key = f"q.{predicate['question_id']}"
            if predicate["operator"] != "equals":
                key += "__" + predicate["operator"]
            values = predicate["value"] if isinstance(predicate["value"], list) else [predicate["value"]]
            params[key] = [str(value) for value in values]
        explorer = self.get("responses/", params).data
        direct = self.get("responses/", {"language": "fa", "q." + str(self.rating["id"]) + "__gte": "3"}).data
        self.assertEqual(explorer["count"], direct["count"])
        self.assertEqual(explorer["count"], 2)

    def test_saved_view_accepts_normalized_frontend_payload(self):
        # Shape produced by frontend filtersToSavedPayload.
        payload = {
            "name": "Normalized payload",
            "filters": {
                "start": None,
                "end": None,
                "language": "en",
                "participant": None,
                "predicates": [
                    {"question_id": self.choice["id"], "operator": "equals", "value": ["Apple", "Cherry"]},
                    {"question_id": self.rating["id"], "operator": "gte", "value": [4]},
                ],
            },
            "columns": ["submitted_at", "language"],
            "shared": False,
        }
        created = self.client.post(self.url + "views/", payload, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        stored = created.data["filters"]
        self.assertEqual(stored["language"], "en")
        self.assertEqual(len(stored["predicates"]), 2)
        # The stored view replays to the same explorer rows as the equivalent query.
        params = {
            "language": "en",
            "q." + str(self.choice["id"]): ["Apple", "Cherry"],
            "q." + str(self.rating["id"]) + "__gte": "4",
        }
        replayed = self.get("responses/", params).data
        self.assertEqual(replayed["count"], 2)
        # 2: Apple/en/4, 10: Cherry/fa/4 -> only #2 is English. Check with fa too.
        self.assertEqual(replayed["results"][0]["id"], self.submissions[2])

    # -- filter helper unit checks -----------------------------------------
    def test_parse_filters_normalizes_and_rejects_unknown_keys(self):
        parsed = report_rules.parse_filters(
            self.survey,
            {"start": "2025-01-01", "end": "2025-12-31", "language": "fr",
             "q." + str(self.choice["id"]): [self.ids["choice"]["Banana"], "Apple"]},
        )
        self.assertEqual(parsed["start"], "2025-01-01")
        self.assertEqual(parsed["end"], "2025-12-31")
        self.assertEqual(parsed["language"], "fr")
        self.assertEqual(parsed["predicates"], [{
            "question_id": self.choice["id"], "operator": "equals", "value": ["Banana", "Apple"],
        }])
        # Unknown params such as page/sort/format are ignored by the filter parser.
        self.assertEqual(report_rules.parse_filters(self.survey, {"page": "2", "sort": "id", "format": "csv"})["predicates"], [])
