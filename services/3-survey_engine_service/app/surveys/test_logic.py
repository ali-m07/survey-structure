import json
from pathlib import Path
from types import SimpleNamespace

from django.test import TestCase
from rest_framework.exceptions import ValidationError

from .models import Question, Section, Survey
from .services.logic import path, remap_logic
from .services.validation import active_questions, validate_structure


class LogicTests(TestCase):
    def setUp(self):
        self.survey = Survey.objects.create(title="Flow")
        page = Section.objects.create(survey=self.survey, title="Start")
        self.a = Question.objects.create(section=page, question_text="A", question_type="boolean", is_required=True)
        details = Section.objects.create(survey=self.survey, title="Details", order=1)
        self.b = Question.objects.create(section=details, question_text="B", question_type="text", is_required=True)
        self.c = Question.objects.create(section=details, question_text="C", question_type="text", order=1)
        self.yes = {"question": self.a.pk, "operator": "equals", "value": True}

    def test_browser_parity(self):
        cases = json.loads(Path(__file__).with_name("logic_cases.json").read_text())
        for case in cases:
            with self.subTest(case=case["answers"]):
                qs = [SimpleNamespace(section_id=i, **item) for i, section in enumerate(case["sections"]) for item in section]
                values = {int(k): v for k, v in case["answers"].items()}
                self.assertEqual([q.id for q in path(qs, values)], case["expected"])

    def test_jump_into_hidden_page_resumes_on_next_page(self):
        self.a.validation_rules = {"jump_to": {"false": self.c.pk}}
        self.a.save()
        self.b.validation_rules = {"page_if": self.yes}
        self.b.save()
        end = Section.objects.create(survey=self.survey, title="Last", order=2)
        last = Question.objects.create(section=end, question_text="Last", question_type="text")
        validate_structure(self.survey)
        self.assertEqual(active_questions(self.survey, {self.a.pk: False}), [self.a, last])

    def test_precedence_and_copy(self):
        rules = {"routes": [{"when": {"all": [{"any": [self.yes]}]}, "target": "end"}],
                 "jump_to": {"true": self.c.pk}}
        self.a.validation_rules = rules
        self.a.save()
        validate_structure(self.survey)
        self.assertEqual(active_questions(self.survey, {self.a.pk: True}), [self.a])
        remap_logic(rules, {self.a.pk: 100, self.c.pk: 300})
        self.assertEqual(rules["routes"][0]["when"]["all"][0]["any"][0]["question"], 100)
        self.assertEqual(rules["jump_to"]["true"], 300)
        self.assertEqual(rules["routes"][0]["target"], "end")

    def test_invalid_or_unreachable(self):
        deep = self.yes
        for _ in range(6):
            deep = {"all": [deep]}
        for rules in (
            {"display_if": deep},
            {"display_if": {"any": []}},
            {"display_if": {"any": [self.yes] * 64}},
            {"routes": [{"when": self.yes, "target": self.a.pk}]},
            {"display_if": {**self.yes, "value": "true"}},
            {"display_if": {"all": [self.yes, {**self.yes, "value": False}]}},
        ):
            with self.subTest(rules=rules):
                self.b.validation_rules = rules
                self.b.save()
                with self.assertRaises(ValidationError):
                    validate_structure(self.survey)
