from django.test import TestCase

from .models import AuditEvent, Question, Section
from .services.choices import option_ids as create_option_ids
from .test_authoring import AuthoringFixture


class ReorderTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.second = Section.objects.create(survey=self.survey, title="Second", order=1)
        self.follow = Question.objects.create(
            section=self.section, question_type="text", question_text="Explain", order=1
        )
        self.last = Question.objects.create(
            section=self.second, question_type="text", question_text="Last", order=0
        )
        self.reorder_url = self.url + "reorder/"

    def post(self, data, **extra):
        return self.client.post(self.reorder_url, data, format="json", **extra)

    def snapshot(self):
        return (
            list(Section.objects.filter(survey=self.survey).order_by("order", "id")
                 .values_list("pk", "order")),
            list(Question.objects.filter(section__survey=self.survey)
                 .order_by("section_id", "order", "id").values_list("pk", "section_id", "order")),
        )

    def test_full_reorder_persists_orders_and_revision(self):
        response = self.post({
            "sections": [self.second.pk, self.section.pk],
            "questions": {
                str(self.second.pk): [self.last.pk, self.follow.pk],
                str(self.section.pk): [self.score.pk],
            },
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            list(self.survey.sections.order_by("order").values_list("pk", flat=True)),
            [self.second.pk, self.section.pk],
        )
        self.assertEqual(
            list(Question.objects.filter(section=self.second).order_by("order")
                 .values_list("pk", flat=True)),
            [self.last.pk, self.follow.pk],
        )
        self.assertEqual(
            list(Question.objects.filter(section=self.section).order_by("order")
                 .values_list("pk", flat=True)),
            [self.score.pk],
        )
        self.assertEqual([s["id"] for s in response.data["sections"]], [self.second.pk, self.section.pk])
        self.assertEqual(
            [q["id"] for q in response.data["sections"][0]["questions"]],
            [self.last.pk, self.follow.pk],
        )
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 2)
        self.assertTrue(
            AuditEvent.objects.filter(action="reorder.survey", object_id=str(self.survey.pk)).exists()
        )

    def test_cross_section_move(self):
        response = self.post({"questions": {
            str(self.second.pk): [self.score.pk, self.last.pk],
            str(self.section.pk): [self.follow.pk],
        }})
        self.assertEqual(response.status_code, 200, response.data)
        self.score.refresh_from_db()
        self.assertEqual((self.score.section_id, self.score.order), (self.second.pk, 0))
        self.last.refresh_from_db()
        self.assertEqual((self.last.section_id, self.last.order), (self.second.pk, 1))
        self.follow.refresh_from_db()
        self.assertEqual((self.follow.section_id, self.follow.order), (self.section.pk, 0))

        # A section that becomes empty may be omitted from the mapping.
        response = self.post({"questions": {
            str(self.second.pk): [self.score.pk, self.last.pk, self.follow.pk],
        }})
        self.assertEqual(response.status_code, 200, response.data)
        self.follow.refresh_from_db()
        self.assertEqual((self.follow.section_id, self.follow.order), (self.second.pk, 2))
        self.assertFalse(self.section.questions.exists())

    def test_missing_duplicate_and_unknown_ids_are_rejected(self):
        before = self.snapshot()
        cases = [
            {"sections": [self.section.pk]},
            {"sections": [self.section.pk, self.section.pk]},
            {"sections": [self.section.pk, 999999]},
            {"sections": "not-a-list"},
            {"questions": {str(self.section.pk): [self.score.pk]}},
            {"questions": {
                str(self.section.pk): [self.score.pk, self.follow.pk],
                str(self.second.pk): [self.score.pk, self.last.pk],
            }},
            {"questions": {
                str(self.section.pk): [self.score.pk, self.follow.pk],
                str(self.second.pk): [999999],
            }},
            {"questions": {
                str(self.section.pk): [self.score.pk, self.follow.pk, self.last.pk],
                "999999": [],
            }},
            {"questions": {str(self.section.pk): "not-a-list"}},
            {},
        ]
        for data in cases:
            with self.subTest(data=data):
                response = self.post(data)
                self.assertEqual(response.status_code, 400, response.data)
                self.assertEqual(self.snapshot(), before)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 1)
        self.assertFalse(AuditEvent.objects.filter(action="reorder.survey").exists())

    def test_stale_revision_returns_conflict(self):
        first = self.post({"sections": [self.second.pk, self.section.pk]}, HTTP_IF_MATCH='"1"')
        self.assertEqual(first.status_code, 200, first.data)
        before = self.snapshot()
        stale = self.post({"sections": [self.section.pk, self.second.pk]}, HTTP_IF_MATCH='"1"')
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual(stale.data["code"], "revision_conflict")
        self.assertEqual(stale.data["expected"], 1)
        self.assertEqual(stale.data["current"], 2)
        body = self.post({"sections": [self.section.pk, self.second.pk], "expected_revision": 1})
        self.assertEqual(body.status_code, 409, body.data)
        self.assertEqual(body.data["code"], "revision_conflict")
        self.assertEqual(self.snapshot(), before)

    def test_viewer_cannot_reorder(self):
        before = self.snapshot()
        self.member.role = "viewer"
        self.member.save()
        response = self.post({"sections": [self.second.pk, self.section.pk]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.snapshot(), before)

    def test_breaking_piping_or_jump_rolls_back_everything(self):
        self.score.question_type = "single_choice"
        self.score.options = ["X", "Y"]
        self.score.option_ids = create_option_ids(["X", "Y"])
        self.score.question_text = "Choose"
        self.score.validation_rules = {"jump_to": {"X": self.last.pk}}
        self.score.save()
        self.follow.question_text = f"Why {{{{{self.score.pk}}}}}"
        self.follow.save()
        before = self.snapshot()

        piping = self.post({"questions": {
            str(self.section.pk): [self.follow.pk, self.score.pk],
            str(self.second.pk): [self.last.pk],
        }})
        self.assertEqual(piping.status_code, 400, piping.data)
        self.assertEqual(self.snapshot(), before)

        jumping = self.post({"sections": [self.second.pk, self.section.pk]})
        self.assertEqual(jumping.status_code, 400, jumping.data)
        self.assertEqual(self.snapshot(), before)

        moved = self.post({"questions": {
            str(self.section.pk): [self.follow.pk],
            str(self.second.pk): [self.last.pk, self.score.pk],
        }})
        self.assertEqual(moved.status_code, 400, moved.data)
        self.assertEqual(self.snapshot(), before)

        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 1)
        self.assertFalse(AuditEvent.objects.filter(action="reorder.survey").exists())
