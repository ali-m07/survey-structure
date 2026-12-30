from io import BytesIO
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from openpyxl import load_workbook

from .test_authoring import AuthoringFixture


class TranslationTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.endpoint = self.url + "translations/fr/"
        self.assertEqual(self.append({
            "question_text": "Choose",
            "question_html": "<p>Choose</p>",
            "question_type": "single_choice",
            "options": ["=1+1", "Blue"],
        }).status_code, 201)
        self.choice = self.section.questions.get(question_type="single_choice")

    def test_workbook_review_and_atomic_save(self):
        download = self.client.get(self.endpoint + "?xlsx=1")
        workbook = load_workbook(BytesIO(download.content))
        for key, original, translation, _ in list(workbook.active.rows)[1:]:
            if original.value == "=1+1":
                self.assertEqual(original.data_type, "s")
                translation.value = "Deux"
            if original.value == "Choose":
                translation.value = "Choisissez"
            if original.value == "<p>Choose</p>":
                translation.value = '<p onclick="bad()">Choisissez</p>'
        stream = BytesIO()
        workbook.save(stream)
        upload = SimpleUploadedFile("fr.xlsx", stream.getvalue())
        response = self.client.post(self.endpoint, {"file": upload}, format="multipart")
        self.assertEqual(response.status_code, 200, response.data)
        self.choice.refresh_from_db()
        self.assertEqual(self.choice.translations, {})
        values = {row["key"]: row["value"] for row in response.data["rows"]}
        payload = {"version": response.data["version"], "values": values}
        self.assertEqual(self.client.post(self.endpoint, payload, format="json").status_code, 200)
        self.choice.refresh_from_db()
        self.assertEqual(self.choice.translations["fr"]["question_text"], "Choisissez")
        self.assertNotIn("onclick", self.choice.translations["fr"]["question_html"])
        self.assertEqual(self.choice.option_translations[self.choice.option_ids[0]]["fr"], "Deux")
        self.assertEqual(self.client.post(self.endpoint, payload, format="json").status_code, 409)

    def test_dual_display_does_not_duplicate_a_question_or_change_its_answer_key(self):
        for invalid in ("fa", "es", []):
            response = self.client.patch(self.url, {"settings": {"language": "fa", "secondary_language": invalid}}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
        settings = {"language": "fa", "secondary_language": "fr"}
        response = self.client.patch(self.url, {"settings": settings}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.survey.refresh_from_db()
        self.survey.status = "active"
        self.survey.save()
        public = f"/api/v1/survey/public/surveys/{self.survey.pk}/"
        data = self.client.get(public).data
        self.assertEqual(data["settings"]["secondary_language"], "fr")
        questions = data["sections"][0]["questions"]
        self.assertEqual(sum(q["id"] == self.choice.pk for q in questions), 1)
        for language in ("fa", "fr"):
            result = self.client.post(public + "submit/", {
                "language": language, "response_id": str(uuid4()),
                "answers": [{"question": self.choice.pk, "value": "Blue"}],
            }, format="json")
            self.assertEqual(result.status_code, 201, result.data)
            answer = self.choice.answers.get(submission_id=result.data["id"])
            self.assertEqual(answer.selected_option_ids, [self.choice.option_ids[1]])

    def test_draft_permissions(self):
        self.member.role = "viewer"
        self.member.save()
        self.assertEqual(self.client.get(self.endpoint).status_code, 403)
        self.member.role = "editor"
        self.member.save()
        self.survey.status = "active"
        self.survey.save()
        self.assertEqual(self.client.get(self.endpoint).status_code, 400)
