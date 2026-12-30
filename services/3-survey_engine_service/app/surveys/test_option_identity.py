import csv
import io
import json
import uuid

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Answer, Submission
from .services.choices import NONE_VALUE, OTHER_PREFIX
from .test_authoring import AuthoringFixture


class OptionIdentityTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        from django.core.cache import cache
        cache.clear()
        self.public = APIClient()

    def make_choice(self, kind="single_choice", options=("Yes", "No"), rules=None):
        payload = {
            "section": self.section.pk,
            "question_text": f"Pick {kind}",
            "question_type": kind,
            "options": list(options),
        }
        if rules:
            payload["validation_rules"] = rules
        response = self.client.post("/api/v1/survey/questions/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def publish(self):
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)

    def submit(self, answers):
        response = self.public.post(
            f"/api/v1/survey/public/surveys/{self.survey.pk}/submit/",
            {"response_id": str(uuid.uuid4()), "answers": answers},
            format="json",
        )
        return response

    def rename(self, question, labels):
        self.survey.status = "draft"
        self.survey.save(update_fields=["status"])
        response = self.client.patch(
            f"/api/v1/survey/questions/{question['id']}/",
            {"options": labels, "option_ids": question["option_ids"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def analytics_item(self, question_id):
        report = self.client.get(self.url + "analytics/")
        self.assertEqual(report.status_code, 200, report.data)
        return next(item for item in report.data["questions"] if item["id"] == question_id)

    def test_selected_ids_follow_renamed_option_label(self):
        question = self.make_choice("single_choice")
        ids = dict(zip(question["options"], question["option_ids"]))
        self.publish()
        submitted = self.submit([{"question": question["id"], "value": "Yes"}])
        self.assertEqual(submitted.status_code, 201, submitted.data)
        answer = Answer.objects.get(question_id=question["id"])
        self.assertEqual(answer.selected_option_ids, [ids["Yes"]])
        self.assertEqual(answer.answer_value, "Yes")

        self.rename(question, ["Absolutely", "No"])
        item = self.analytics_item(question["id"])
        self.assertEqual(item["distribution"], {"Absolutely": 1})
        self.assertEqual(item["answers_with_ids"], 1)
        self.assertEqual(item["options"], [
            {"id": ids["Yes"], "label": "Absolutely"},
            {"id": ids["No"], "label": "No"},
        ])

    def test_legacy_answers_without_ids_fall_back_to_labels(self):
        question = self.make_choice("single_choice")
        ids = dict(zip(question["options"], question["option_ids"]))
        self.publish()
        self.assertEqual(self.submit([{"question": question["id"], "value": "Yes"}]).status_code, 201)
        legacy = Submission.objects.create(survey=self.survey)
        Answer.objects.create(submission=legacy, question_id=question["id"], answer_value="No")

        self.rename(question, ["Absolutely", "No"])
        item = self.analytics_item(question["id"])
        self.assertEqual(item["distribution"], {"Absolutely": 1, "No": 1})
        self.assertEqual(item["answers_with_ids"], 1)
        self.assertEqual(item["options"][0], {"id": ids["Yes"], "label": "Absolutely"})

    def test_sentinels_and_other_store_empty_ids(self):
        question = self.make_choice(
            "multiple_choice", ("A", "B"), {"allow_other": True, "allow_none": True}
        )
        ids = dict(zip(question["options"], question["option_ids"]))
        self.publish()
        self.assertEqual(self.submit([
            {"question": question["id"], "value": [OTHER_PREFIX + "Something else"]},
        ]).status_code, 201)
        self.assertEqual(self.submit([
            {"question": question["id"], "value": [NONE_VALUE]},
        ]).status_code, 201)
        self.assertEqual(self.submit([
            {"question": question["id"], "value": ["A", OTHER_PREFIX + "Extra"]},
        ]).status_code, 201)
        stored = list(
            Answer.objects.filter(question_id=question["id"]).order_by("id")
            .values_list("selected_option_ids", flat=True)
        )
        self.assertEqual(stored, [[], [], [ids["A"]]])

        item = self.analytics_item(question["id"])
        self.assertEqual(item["distribution"], {
            "Other: Something else": 1,
            "None of the above": 1,
            "A": 1,
            "Other: Extra": 1,
        })
        self.assertEqual(item["answers_with_ids"], 1)

        self.rename(question, ["Alpha", "B"])
        item = self.analytics_item(question["id"])
        self.assertEqual(item["distribution"], {
            "Other: Something else": 1,
            "None of the above": 1,
            "Alpha": 1,
            "Other: Extra": 1,
        })

    def test_ranking_and_scale_store_ids(self):
        ranking = self.make_choice("ranking", ("First", "Second"))
        scale = self.make_choice("scale", ("Low", "High"))
        ranking_ids = dict(zip(ranking["options"], ranking["option_ids"]))
        scale_ids = dict(zip(scale["options"], scale["option_ids"]))
        self.publish()
        self.assertEqual(self.submit([
            {"question": ranking["id"], "value": ["Second", "First"]},
            {"question": scale["id"], "value": "High"},
        ]).status_code, 201)
        self.assertEqual(
            Answer.objects.get(question_id=ranking["id"]).selected_option_ids,
            [ranking_ids["Second"], ranking_ids["First"]],
        )
        self.assertEqual(
            Answer.objects.get(question_id=scale["id"]).selected_option_ids,
            [scale_ids["High"]],
        )

    def test_exports_include_stable_codes_column(self):
        question = self.make_choice("single_choice")
        ids = dict(zip(question["options"], question["option_ids"]))
        self.publish()
        self.assertEqual(self.submit([{"question": question["id"], "value": "Yes"}]).status_code, 201)
        url = self.url + "export/"

        response = self.client.get(url, {"format": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(bytes([239, 187, 191])))
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        codes_header = f"{question['id']}: {question['question_text']} [codes]"
        self.assertIn(codes_header, rows[0])
        self.assertTrue(all(len(row) == len(rows[0]) for row in rows))
        column = rows[0].index(codes_header)
        self.assertEqual(json.loads(rows[1][column]), [ids["Yes"]])
        self.assertIn("Yes", rows[1][rows[0].index(f"{question['id']}: {question['question_text']}")])

        from openpyxl import load_workbook
        response = self.client.get(url, {"format": "xlsx"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"PK"))
        sheet = load_workbook(io.BytesIO(response.content)).active
        values = [[cell.value for cell in row] for row in sheet]
        self.assertIn(codes_header, values[0])
        column = values[0].index(codes_header)
        self.assertEqual(json.loads(values[1][column]), [ids["Yes"]])

        response = self.client.get(url, {"format": "pdf"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_exports_without_ids_keep_legacy_shape(self):
        question = self.make_choice(
            "multiple_choice", ("A", "B"), {"allow_other": True, "allow_none": True}
        )
        self.publish()
        self.assertEqual(self.submit([
            {"question": question["id"], "value": [NONE_VALUE]},
        ]).status_code, 201)
        response = self.client.get(self.url + "export/", {"format": "csv"})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"None of the above", response.content)
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        self.assertNotIn(f"{question['id']}: {question['question_text']} [codes]", rows[0])
