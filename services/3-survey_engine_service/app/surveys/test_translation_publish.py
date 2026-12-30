import csv
import io
import json
import uuid

from django.test import TestCase

from .test_authoring import AuthoringFixture


class TranslationPublishTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.append({
            "question_text": "Choose",
            "question_type": "single_choice",
            "options": ["Red", "Blue"],
        }).status_code, 201)
        self.choice = self.section.questions.get(question_type="single_choice")

    def require(self, languages):
        self.survey.settings = {**self.survey.settings, "required_languages": languages}
        self.survey.save(update_fields=["settings"])

    def translate(self, locale="en"):
        self.survey.translations = {locale: {"title": "Experience " + locale.upper()}}
        self.survey.save(update_fields=["translations"])
        self.section.translations = {locale: {"title": "Feedback " + locale.upper()}}
        self.section.save(update_fields=["translations"])
        self.score.translations = {locale: {"question_text": "Recommend " + locale.upper() + "?"}}
        self.score.save(update_fields=["translations"])
        self.choice.translations = {locale: {"question_text": "Choose " + locale.upper()}}
        self.choice.option_translations = {
            option_id: {locale: label}
            for option_id, label in zip(self.choice.option_ids, ["Rouge", "Bleu"])
        }
        self.choice.save(update_fields=["translations", "option_translations"])

    def submit(self, answers):
        return self.client.post(
            f"/api/v1/survey/public/surveys/{self.survey.pk}/submit/",
            {"response_id": str(uuid.uuid4()), "answers": answers},
            format="json",
        )

    def test_publish_without_required_languages_is_unchanged(self):
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.status, "active")
        self.assertEqual(self.survey.published_revision, self.survey.revision)

    def test_missing_required_translations_block_publish(self):
        self.require(["en"])
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 400, response.data)
        missing = response.data["translations"]["missing"]
        keys = {item["key"] for item in missing}
        self.assertIn(f"survey.{self.survey.pk}.title", keys)
        self.assertIn(f"section.{self.section.pk}.title", keys)
        self.assertIn(f"question.{self.score.pk}.question_text", keys)
        self.assertIn(f"question.{self.choice.pk}.question_text", keys)
        self.assertIn(f"question.{self.choice.pk}.{self.choice.option_ids[0]}", keys)
        self.assertTrue(all(item["locale"] == "en" for item in missing))
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.status, "draft")
        self.assertIsNone(self.survey.published_revision)

    def test_missing_list_is_capped_at_fifty(self):
        from app.surveys.models import Question
        Question.objects.bulk_create([
            Question(section=self.section, question_text=f"Question {i}", question_type="text", order=i + 1)
            for i in range(60)
        ])
        self.require(["en"])
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(len(response.data["translations"]["missing"]), 50)

    def test_complete_translations_publish_with_revision(self):
        self.require(["en"])
        self.translate("en")
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.status, "active")
        self.assertEqual(self.survey.published_revision, self.survey.revision)
        revision = self.survey.revisions.get(number=self.survey.revision)
        self.assertTrue(revision.published)

    def test_matrix_labels_are_required(self):
        self.assertEqual(self.append({
            "question_text": "Grid",
            "question_type": "matrix",
            "validation_rules": {"rows": ["Row A"], "columns": ["Col A"]},
        }).status_code, 201)
        matrix = self.section.questions.get(question_type="matrix")
        self.require(["en"])
        self.translate("en")
        matrix.translations = {"en": {"question_text": "Grid EN"}}
        matrix.save(update_fields=["translations"])
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 400, response.data)
        keys = {item["key"] for item in response.data["translations"]["missing"]}
        self.assertIn(f"question.{matrix.pk}.matrix_rows_Row A", keys)
        self.assertIn(f"question.{matrix.pk}.matrix_columns_Col A", keys)
        matrix.translations = {"en": {
            "question_text": "Grid EN",
            "matrix_rows_Row A": "Rang A",
            "matrix_columns_Col A": "Colonne A",
        }}
        matrix.save(update_fields=["translations"])
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)

    def test_invalid_required_languages_are_rejected(self):
        for invalid in ("en", ["de"], ["en", "en"], ["fa", "en", "fr", "fa"], [1], None):
            self.survey.settings = {"required_languages": invalid}
            self.survey.save(update_fields=["settings"])
            response = self.client.post(self.url + "publish/")
            self.assertEqual(response.status_code, 400, (invalid, response.data))
            self.assertIn("required_languages", response.data)
            self.survey.refresh_from_db()
            self.assertEqual(self.survey.status, "draft")

    def test_export_localizes_headers_and_labels(self):
        self.require(["en"])
        self.translate("en")
        self.assertEqual(self.client.post(self.url + "publish/").status_code, 200)
        self.assertEqual(self.submit([{"question": self.choice.pk, "value": "Red"}]).status_code, 201)
        url = self.url + "export/"

        default = self.client.get(url, {"format": "csv"})
        self.assertEqual(default.status_code, 200)
        default_rows = list(csv.reader(io.StringIO(default.content.decode("utf-8-sig"))))
        self.assertIn(f"{self.choice.pk}: Choose", default_rows[0])
        self.assertIn(f"{self.choice.pk}: Choose [codes]", default_rows[0])
        default_column = default_rows[0].index(f"{self.choice.pk}: Choose")
        self.assertEqual(json.loads(default_rows[1][default_column]), "Red")

        localized = self.client.get(url, {"format": "csv", "locale": "en"})
        self.assertEqual(localized.status_code, 200)
        localized_rows = list(csv.reader(io.StringIO(localized.content.decode("utf-8-sig"))))
        self.assertIn(f"{self.choice.pk}: Choose EN", localized_rows[0])
        self.assertIn(f"{self.choice.pk}: Choose EN [codes]", localized_rows[0])
        self.assertNotIn(f"{self.choice.pk}: Choose", localized_rows[0])
        column = localized_rows[0].index(f"{self.choice.pk}: Choose EN")
        self.assertEqual(json.loads(localized_rows[1][column]), "Rouge")
        codes_column = localized_rows[0].index(f"{self.choice.pk}: Choose EN [codes]")
        self.assertEqual(json.loads(localized_rows[1][codes_column]), [self.choice.option_ids[0]])

        from openpyxl import load_workbook
        xlsx = self.client.get(url, {"format": "xlsx", "locale": "en"})
        self.assertEqual(xlsx.status_code, 200)
        sheet = load_workbook(io.BytesIO(xlsx.content)).active
        values = [[cell.value for cell in row] for row in sheet]
        self.assertIn(f"{self.choice.pk}: Choose EN", values[0])
        self.assertEqual(json.loads(values[1][values[0].index(f"{self.choice.pk}: Choose EN")]), "Rouge")

        pdf = self.client.get(url, {"format": "pdf", "locale": "en"})
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

        self.assertEqual(self.client.get(url, {"format": "csv", "locale": "de"}).status_code, 400)
