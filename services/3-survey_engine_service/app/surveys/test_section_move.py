from django.test import TestCase

from .models import Question, Survey
from .test_authoring import AuthoringFixture


class SectionMoveTests(AuthoringFixture, TestCase):
    def move(self, destination="new"):
        return self.client.post(
            f"/api/v1/survey/questions/{self.score.pk}/move-section/",
            {"from_section": self.section.pk, "section": destination, "title": "Aftercare"},
            format="json",
        )

    def test_create_and_move_once(self):
        response = self.move()
        self.assertEqual(response.status_code, 200, response.data)
        section = self.survey.sections.get(title="Aftercare")
        self.assertEqual(section.questions.get().id, self.score.id)
        self.assertEqual(self.move().status_code, 400)
        self.assertEqual(self.survey.sections.count(), 2)

    def test_invalid_moves_are_atomic(self):
        other = Survey.objects.create(title="Separate", tenant_id="a")
        destination = other.sections.create(title="Private")
        self.assertEqual(self.move(destination.pk).status_code, 404)
        Question.objects.create(section=self.section, question_type="text", order=1,
                                question_text="Explain {{%s}}" % self.score.pk)
        self.assertEqual(self.move().status_code, 400)
        self.assertEqual(self.survey.sections.count(), 1)
        self.assertEqual(self.section.questions.count(), 2)
