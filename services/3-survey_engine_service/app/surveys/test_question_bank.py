from django.contrib.auth.models import User
from django.test import TestCase

from .models import Membership, Question, QuestionBankItem, Section, Survey
from .test_authoring import AuthoringFixture

BANK = "/api/v1/survey/question-bank/"
GALLERY = "/api/v1/survey/templates/gallery/"


def sample_questions():
    return [
        {
            "question_text": "چقدر راضی بودی؟",
            "question_type": "rating",
            "is_required": True,
            "options": [],
            "validation_rules": {"min": 1, "max": 5},
            "question_html": "",
            "translations": {"en": {"question_text": "How satisfied?"}, "fr": {"question_text": "Satisfait ?"}},
            "option_translations": {},
        },
        {
            "question_text": "چرا {{1}}؟",
            "question_type": "text",
            "is_required": False,
            "options": [],
            "validation_rules": {"display_if": {"question": 1, "operator": "greater_than", "value": 3}},
            "question_html": "<p>چرا {{1}}؟</p>",
            "translations": {},
            "option_translations": {},
        },
    ]


class QuestionBankTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.other_user = User.objects.create_user("other")
        Membership.objects.create(user=self.other_user, tenant_id="b", role="editor")
        self.other_client = self.api_client()
        self.other_client.force_authenticate(self.other_user)
        self.viewer = User.objects.create_user("viewer")
        Membership.objects.create(user=self.viewer, tenant_id="a", role="viewer")
        self.viewer_client = self.api_client()
        self.viewer_client.force_authenticate(self.viewer)

    def create_item(self, client=None, **overrides):
        data = {
            "title": "رضایت مشتری",
            "description": "بلوک آماده بازخورد",
            "category": "feedback",
            "tags": ["feedback", "rating"],
            "language": "fa",
            "questions": sample_questions(),
        }
        data.update(overrides)
        return (client or self.client).post(BANK, data, format="json")

    def test_crud_and_tenant_isolation(self):
        created = self.create_item()
        self.assertEqual(created.status_code, 201, created.data)
        item_id = created.data["id"]
        self.assertEqual(created.data["version"], 1)
        self.assertEqual(created.data["question_types"], ["rating", "text"])
        self.assertFalse(created.data["favorite"])

        detail = self.client.get(f"{BANK}{item_id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["title"], "رضایت مشتری")

        patched = self.client.patch(f"{BANK}{item_id}/", {"title": "به‌روزرسانی"}, format="json")
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["version"], 2)
        self.assertEqual(patched.data["title"], "به‌روزرسانی")

        # Another organization sees nothing and gets 404 for the private item.
        listing = self.other_client.get(BANK)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(self.other_client.get(f"{BANK}{item_id}/").status_code, 404)
        self.assertEqual(
            self.other_client.patch(f"{BANK}{item_id}/", {"title": "hack"}, format="json").status_code, 404
        )
        self.assertEqual(self.other_client.delete(f"{BANK}{item_id}/").status_code, 404)
        self.assertEqual(
            self.other_client.post(f"{BANK}{item_id}/favorite/").status_code, 404
        )

    def test_viewer_is_read_only(self):
        created = self.create_item()
        item_id = created.data["id"]
        self.assertEqual(self.viewer_client.get(BANK).status_code, 200)
        self.assertEqual(self.viewer_client.get(f"{BANK}{item_id}/").status_code, 200)
        self.assertEqual(self.create_item(client=self.viewer_client).status_code, 403)
        self.assertEqual(
            self.viewer_client.patch(f"{BANK}{item_id}/", {"title": "x"}, format="json").status_code, 403
        )
        self.assertEqual(self.viewer_client.delete(f"{BANK}{item_id}/").status_code, 403)
        self.assertEqual(self.viewer_client.post(f"{BANK}{item_id}/favorite/").status_code, 403)

    def test_filters_search_category_type_favorite_and_archive(self):
        first = self.create_item().data
        second = self.create_item(
            title="رویداد سالانه",
            description="بازخورد رویداد",
            category="events",
            tags=["event"],
            language="en",
            questions=[{"question_text": "Rate the event", "question_type": "rating", "options": [], "validation_rules": {"min": 1, "max": 5}}],
        ).data
        # Search matches title, description and tags.
        self.assertEqual(self.client.get(BANK, {"search": "رویداد"}).data["count"], 1)
        self.assertEqual(self.client.get(BANK, {"search": "feedback"}).data["count"], 1)
        self.assertEqual(self.client.get(BANK, {"category": "events"}).data["count"], 1)
        self.assertEqual(self.client.get(BANK, {"language": "en"}).data["count"], 1)
        self.assertEqual(self.client.get(BANK, {"type": "text"}).data["count"], 1)

        toggled = self.client.post(f"{BANK}{first['id']}/favorite/")
        self.assertEqual(toggled.status_code, 200)
        self.assertTrue(toggled.data["favorite"])
        self.assertEqual(self.client.get(BANK, {"favorite": "1"}).data["count"], 1)
        # Favorites are per user.
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(BANK, {"favorite": "1"}).data["count"], 1)
        off = self.client.post(f"{BANK}{first['id']}/favorite/")
        self.assertFalse(off.data["favorite"])
        self.assertEqual(self.client.get(BANK, {"favorite": "1"}).data["count"], 0)

        # Archiving hides from the default list but remains queryable.
        self.assertEqual(self.client.delete(f"{BANK}{first['id']}/").status_code, 204)
        self.assertEqual(self.client.get(BANK).data["count"], 1)
        self.assertEqual(self.client.get(BANK, {"archived": "1"}).data["count"], 1)
        self.assertTrue(self.client.get(f"{BANK}{first['id']}/").data["archived"])
        self.assertEqual(QuestionBankItem.objects.count(), 2)
        self.assertEqual(second["id"] != first["id"], True)

    def test_pagination_returns_twenty_per_page(self):
        for index in range(22):
            self.create_item(title=f"Item {index}")
        page1 = self.client.get(BANK)
        self.assertEqual(page1.data["count"], 22)
        self.assertEqual(len(page1.data["results"]), 20)
        page2 = self.client.get(BANK, {"page": 2})
        self.assertEqual(len(page2.data["results"]), 2)

    def test_create_rejects_unknown_fields_and_invalid_questions(self):
        bad = self.client.post(BANK, {"title": "x", "questions": sample_questions(), "extra": 1}, format="json")
        self.assertEqual(bad.status_code, 400)
        bad_q = self.create_item(questions=[{"question_text": "Q", "question_type": "single_choice", "options": []}])
        self.assertEqual(bad_q.status_code, 400)
        too_many = self.create_item(questions=[{"question_text": f"Q{i}"} for i in range(51)])
        self.assertEqual(too_many.status_code, 400)
        bad_tag = self.create_item(tags=["x" * 41])
        self.assertEqual(bad_tag.status_code, 400)

    def test_insert_bank_appends_questions_remaps_and_bumps_revision(self):
        item = self.create_item().data
        response = self.client.post(
            f"/api/v1/survey/surveys/{self.survey.pk}/insert-bank/",
            {"item": item["id"]},
            format="json",
            HTTP_IF_MATCH='"1"',
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["revision"], 2)
        self.assertGreaterEqual(response.data["remapped_references"], 2)
        questions = list(self.section.questions.order_by("order", "id"))
        self.assertEqual(len(questions), 3)
        new_rating, new_text = questions[1], questions[2]
        self.assertEqual(new_rating.question_type, "rating")
        self.assertEqual(new_text.question_text, f"چرا {{{{{new_rating.pk}}}}}؟")
        self.assertEqual(new_text.question_html, f"<p>چرا {{{{{new_rating.pk}}}}}؟</p>")
        self.assertEqual(new_text.validation_rules["display_if"]["question"], new_rating.pk)
        # The pre-existing question is preserved.
        self.assertEqual(questions[0].pk, self.score.pk)

    def test_insert_bank_creates_section_when_none_exists(self):
        survey = Survey.objects.create(title="Empty", tenant_id="a", created_by_id=str(self.user.pk))
        item = self.create_item().data
        response = self.client.post(
            f"/api/v1/survey/surveys/{survey.pk}/insert-bank/",
            {"item": item["id"]},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(survey.sections.count(), 1)
        self.assertEqual(survey.sections.first().questions.count(), 2)

    def test_insert_bank_stale_if_match_conflicts(self):
        item = self.create_item().data
        self.assertEqual(
            self.client.post(f"{self.url}insert-bank/", {"item": item["id"]}, format="json").status_code, 201
        )
        stale = self.client.post(
            f"{self.url}insert-bank/",
            {"item": item["id"]},
            format="json",
            HTTP_IF_MATCH='"1"',
        )
        self.assertEqual(stale.status_code, 409, stale.data)
        self.assertEqual(stale.data["code"], "revision_conflict")
        self.assertEqual(stale.data["expected"], 1)
        self.assertEqual(stale.data["current"], 2)
        self.assertEqual(self.section.questions.count(), 3)

    def test_insert_bank_unknown_reference_is_rejected_atomically(self):
        bad = self.create_item(
            questions=[
                {"question_text": "First", "question_type": "text"},
                {"question_text": "Broken {{99}}", "question_type": "text"},
            ]
        ).data
        response = self.client.post(f"{self.url}insert-bank/", {"item": bad["id"]}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(self.section.questions.count(), 1)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, 1)

    def test_insert_bank_respects_viewer_and_other_tenant(self):
        item = self.create_item().data
        self.assertEqual(self.other_client.post(f"{self.url}insert-bank/", {"item": item["id"]}, format="json").status_code, 404)
        self.assertEqual(self.viewer_client.post(f"{self.url}insert-bank/", {"item": item["id"]}, format="json").status_code, 403)

    def test_employee_templates_save_insert_and_branch_on_local_ratings(self):
        from .services.logic import path
        from .services.validation import validate_structure

        entries = {item["key"]: item for item in self.client.get(GALLERY).data}
        for key in ("pulse", "engagement", "onboarding-7", "onboarding-30",
                    "onboarding-90", "exit", "candidate", "training-pre",
                    "training-post", "team-safety", "internal-service", "event-review"):
            with self.subTest(key=key):
                entry = entries[key]
                for label in ("هدف", "مخاطب", "مقیاس", "گزارش", "اقدام"):
                    self.assertIn(label, entry["description"])
                saved = self.create_item(**{k: entry[k] for k in (
                    "title", "description", "language", "category", "questions"
                )})
                self.assertEqual(saved.status_code, 201, saved.data)
                response = self.client.post(f"{self.url}insert-bank/", {"item": saved.data["id"]}, format="json")
                self.assertEqual(response.status_code, 201, response.data)
                first, second, comment = reversed(self.section.questions.order_by("-id")[:3])
                block = [first, second, comment]
                for obj in block:
                    self.assertEqual(set(obj.translations), {"en", "fr"})
                self.assertEqual(list(path(block, {first.id: 4, second.id: 5})), block[:2])
                self.assertEqual(list(path(block, {first.id: 5, second.id: 3})), block)
                self.assertEqual(list(path(block, {first.id: 1})), block)
        validate_structure(self.survey)

    def test_gallery_has_translated_starter_sets(self):
        response = self.client.get(GALLERY)
        self.assertEqual(response.status_code, 200)
        sets = response.data
        self.assertEqual({s["category"] for s in sets}, {"feedback", "satisfaction", "events", "research"})
        for entry in sets:
            self.assertTrue(entry["builtin"])
            self.assertTrue(entry["editable_starting_point"])
            self.assertEqual(set(entry["languages"]), {"fa", "en", "fr"})
            self.assertGreaterEqual(len(entry["questions"]), 3)
            for question in entry["questions"]:
                self.assertTrue(question["question_text"].strip())
                for locale in ("en", "fr"):
                    self.assertTrue(question["translations"][locale]["question_text"].strip())
        # Inserting a gallery set works and creates the section/questions.
        inserted = self.client.post(f"{self.url}insert-bank/", {"gallery": "feedback"}, format="json")
        self.assertEqual(inserted.status_code, 201, inserted.data)
        self.assertEqual(self.section.questions.count(), 5)
        self.assertEqual(self.client.post(f"{self.url}insert-bank/", {"gallery": "nope"}, format="json").status_code, 400)

    def test_insert_bank_rejects_unknown_item_from_other_org(self):
        item = self.create_item().data
        self.assertEqual(self.other_client.post(f"{self.url}insert-bank/", {"item": item["id"]}, format="json").status_code, 404)
