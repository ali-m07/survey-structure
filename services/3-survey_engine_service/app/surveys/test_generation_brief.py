import io
import json
from unittest.mock import patch
from urllib.error import URLError

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from .models import AuditEvent, OrganizationAIPolicy, Question, Section, Survey
from .services import generation
from .test_authoring import AuthoringFixture

PROVIDER = dict(
    SURVEY_AI_PROVIDER="ollama",
    SURVEY_AI_URL="http://ai.test",
    SURVEY_AI_MODEL="test-model",
    SURVEY_AI_API_KEY="",
    GENERATION_TIMEOUT=5,
)


def valid_question(text="How satisfied are you with the onboarding?", kind="text", options=None, rules=None):
    return {
        "question_text": text,
        "question_type": kind,
        "is_required": False,
        "options": options or [],
        "validation_rules": rules or {},
    }


def valid_proposal(count=1, text="How satisfied are you with the onboarding?"):
    return {
        "title": "Onboarding survey",
        "description": "Understand the first month.",
        "sections": [{"title": "Questions", "questions": [valid_question(f"{text} {i}" if count > 1 else text) for i in range(count)]}],
    }


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def provider_body(proposal, provider="ollama"):
    content = json.dumps(proposal)
    if provider == "ollama":
        return json.dumps({"message": {"content": content}}).encode()
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


class GenerationFixture(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        OrganizationAIPolicy.objects.create(tenant_id=self.survey.tenant_id, enabled=True)
        self.gen_url = self.url + "generate/"
        self.apply_url = self.url + "apply-generated/"
        self.alternatives_url = self.url + "generate/alternatives/"
        self.cancel_url = self.url + "generate/cancel/"
        self.brief = {"objective": "Understand why new employees struggle in month one", "audience": "New hires",
                      "language": "en", "count": 1, "types": ["text"]}


class AIPolicyTests(GenerationFixture):
    @override_settings(**PROVIDER)
    def test_admin_opt_in_budget_and_model_audit(self):
        OrganizationAIPolicy.objects.all().delete()
        url = '/api/v1/survey/ai-policy/'
        with patch.object(generation, 'urlopen') as provider:
            self.assertEqual(self.client.post(self.gen_url, self.brief, format='json').status_code, 403)
            provider.assert_not_called()
            self.assertEqual(self.client.patch(url, {'enabled': True}, format='json').status_code, 403)
            self.member.role = 'admin'
            self.member.save(update_fields=['role'])
            settings_response = self.client.patch(url, {'enabled': True, 'daily_calls': 1}, format='json')
            self.assertEqual(settings_response.status_code, 200)
            provider.return_value = FakeResponse(provider_body(valid_proposal()))
            self.assertEqual(self.client.post(self.gen_url, self.brief, format='json').status_code, 200)
            self.assertEqual(self.client.post(self.gen_url, self.brief, format='json').status_code, 429)
            self.assertEqual(provider.call_count, 1)
        event = AuditEvent.objects.get(action='ai.provider.call')
        self.assertEqual(event.detail['model'], 'test-model')
        self.assertEqual(event.detail['prompt_version'], 1)
        self.assertNotIn(self.brief['objective'], str(event.detail))
        self.assertEqual(self.client.get(url, HTTP_X_TENANT_ID='other').status_code, 403)


class BriefValidationTests(GenerationFixture):
    def test_valid_brief_is_normalized(self):
        brief = generation.validate_brief({"goal": "Learn onboarding friction", "audience": " New hires ",
                                           "language": "en", "count": 3, "types": ["text", "text", "rating"],
                                           "tone": "neutral", "topics": [" tools ", " support"]})
        self.assertEqual(brief["objective"], "Learn onboarding friction")
        self.assertEqual(brief["audience"], "New hires")
        self.assertEqual(brief["types"], ["text", "rating"])
        self.assertEqual(brief["topics"], ["tools", "support"])
        self.assertEqual(brief["count"], 3)

    def test_brief_bounds_and_unknown_keys(self):
        bad_cases = [
            {"objective": "x", "count": 0}, {"objective": "x", "count": 51}, {"objective": "x", "count": True},
            {"objective": "x", "language": "de"}, {"objective": "x", "types": ["voice"]},
            {"objective": "x", "audience": "a" * 201}, {"objective": "o" * 501},
            {"objective": "x", "tone": "t" * 51}, {"objective": "x", "topics": [str(i) for i in range(11)]},
            {"objective": "x", "unknown": 1}, {"objective": "   "}, {"audience": "a"},
        ]
        for data in bad_cases:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                generation.validate_brief(data)

    def test_generate_endpoint_rejects_invalid_brief_with_400(self):
        response = self.client.post(self.gen_url, {"brief": {"objective": "x", "count": 99}}, format="json")
        self.assertEqual(response.status_code, 400, response.data)


class ProposalValidationTests(GenerationFixture):
    def test_unknown_key_rejected(self):
        proposal = valid_proposal()
        proposal["extra"] = True
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_unsupported_type_rejected(self):
        proposal = valid_proposal()
        proposal["sections"][0]["questions"][0]["question_type"] = "voice"
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_choice_requires_options_and_scalar_rejects_options(self):
        proposal = valid_proposal()
        proposal["sections"][0]["questions"][0]["question_type"] = "single_choice"
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)
        proposal["sections"][0]["questions"][0]["question_type"] = "text"
        proposal["sections"][0]["questions"][0]["options"] = ["a"]
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_inapplicable_rule_and_unknown_rule_rejected(self):
        proposal = valid_proposal()
        proposal["sections"][0]["questions"][0]["validation_rules"] = {"min": 1}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)
        proposal["sections"][0]["questions"][0]["validation_rules"] = {"display_if": {"question": 0, "operator": "equals", "value": 1}}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_bad_condition_reference_rejected(self):
        # display_if referencing a later/unknown index
        proposal = valid_proposal(count=2)
        proposal["sections"][0]["questions"][0]["validation_rules"] = {
            "display_if": {"question": 1, "operator": "equals", "value": "yes"}}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_forward_display_if_is_accepted_and_validated(self):
        proposal = valid_proposal(count=2)
        proposal["sections"][0]["questions"][0]["question_type"] = "single_choice"
        proposal["sections"][0]["questions"][0]["options"] = ["Yes", "No"]
        proposal["sections"][0]["questions"][1]["validation_rules"] = {
            "display_if": {"question": 0, "operator": "equals", "value": "Yes"}}
        clean = generation.validate_proposal(proposal)
        self.assertEqual(clean["sections"][0]["questions"][1]["validation_rules"]["display_if"]["question"], 0)

    def test_invalid_condition_value_rejected(self):
        proposal = valid_proposal(count=2)
        proposal["sections"][0]["questions"][0]["question_type"] = "single_choice"
        proposal["sections"][0]["questions"][0]["options"] = ["Yes", "No"]
        proposal["sections"][0]["questions"][1]["validation_rules"] = {
            "display_if": {"question": 0, "operator": "equals", "value": "Maybe"}}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)

    def test_bad_jump_to_target_rejected(self):
        proposal = valid_proposal(count=2)
        q = proposal["sections"][0]["questions"][0]
        q["question_type"] = "boolean"
        q["validation_rules"] = {"jump_to": {"true": 0}}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)
        q["validation_rules"] = {"jump_to": {"true": 5}}
        with self.assertRaises(ValidationError):
            generation.validate_proposal(proposal)
        q["validation_rules"] = {"jump_to": {"true": 1}}
        self.assertTrue(generation.validate_proposal(proposal))


class DiagnosticsTests(GenerationFixture):
    def codes(self, proposal, existing=None):
        return {w["code"] for w in generation.diagnose_proposal(proposal, existing=existing)["warnings"]}

    def test_each_code_detected(self):
        self.assertIn("ambiguous", self.codes({"sections": [{"questions": [valid_question("Feedback?")]}]}))
        self.assertIn("leading", self.codes({"sections": [{"questions": [valid_question("Don't you agree the tool is useful?")]}]}))
        self.assertIn("duplicate", self.codes({"sections": [{"questions": [valid_question("How useful was the tool?"), valid_question("How useful was the tool?")]}]}))
        self.assertIn("unsupported_type", self.codes({"sections": [{"questions": [valid_question("How useful was the tool?", kind="voice")]}]}))
        self.assertIn("too_long", self.codes({"sections": [{"questions": [valid_question("How " + "very " * 200 + "useful?")]}]}))
        self.assertIn("double_barreled", self.codes({"sections": [{"questions": [valid_question("Was the tool useful and was training clear?")]}]}))

    def test_duplicate_against_existing_and_clean_question(self):
        proposal = valid_proposal(text="How satisfied are you with the onboarding?")
        self.assertNotIn("duplicate", self.codes(proposal))
        self.assertIn("duplicate", self.codes(proposal, existing=["How satisfied are you with the onboarding?"]))
        self.assertEqual(self.codes(proposal), set())

    def test_summary_counts(self):
        result = generation.diagnose_proposal({"sections": [{"questions": [valid_question("Okay?"), valid_question("Don't you agree this works well for everyone?")]}]})
        self.assertEqual(result["summary"]["total"], 2)
        self.assertEqual(result["summary"]["warnings"], len(result["warnings"]))
        self.assertEqual(result["warnings"][0]["question_index"], 0)


class ProviderBehaviourTests(GenerationFixture):
    @override_settings(SURVEY_AI_PROVIDER="", SURVEY_AI_URL="", SURVEY_AI_MODEL="")
    def test_unavailable_returns_503_with_brief_and_creates_nothing(self):
        before = Question.objects.count()
        response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503, response.data)
        self.assertEqual(response.data["status"], "unavailable")
        self.assertEqual(response.data["brief"]["objective"], self.brief["objective"])
        self.assertNotIn("proposal", response.data)
        self.assertEqual(Question.objects.count(), before)

    @override_settings(**PROVIDER)
    def test_timeout_returns_503_and_keeps_brief(self):
        with patch("app.surveys.services.generation.urlopen", side_effect=TimeoutError("timed out")):
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503, response.data)
        self.assertEqual(response.data["status"], "timeout")
        self.assertEqual(response.data["brief"]["objective"], self.brief["objective"])
        self.assertIsNone(response.data.get("proposal"))

    @override_settings(**PROVIDER)
    def test_retry_once_on_transient_failure(self):
        calls = []

        def fake(request, timeout=None):
            calls.append(timeout)
            if len(calls) == 1:
                raise URLError("connection reset")
            return FakeResponse(provider_body(valid_proposal(text="How satisfied are you with onboarding today?")))

        with patch("app.surveys.services.generation.urlopen", side_effect=fake):
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], 5)
        self.assertEqual(response.data["status"], "ok")
        self.assertEqual(response.data["brief"]["language"], "en")
        self.assertIn("diagnostics", response.data)
        self.assertEqual(response.data["proposal"]["sections"][0]["questions"][0]["question_type"], "text")

    @override_settings(**PROVIDER)
    def test_malformed_provider_output_is_invalid_and_not_retried(self):
        malformed = provider_body({"title": "x", "description": "", "sections": [{"title": "S", "questions": [{"question_text": "How are you?", "question_type": "voice", "is_required": False, "options": [], "validation_rules": {}}]}]})
        calls = []

        def fake(request, timeout=None):
            calls.append(1)
            return FakeResponse(malformed)

        with patch("app.surveys.services.generation.urlopen", side_effect=fake):
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503, response.data)
        self.assertEqual(response.data["status"], "invalid")
        self.assertEqual(len(calls), 1)
        self.assertEqual(Question.objects.count(), 1)

    @override_settings(**PROVIDER)
    def test_count_mismatch_and_type_mismatch_are_rejected(self):
        wrong_count = valid_proposal(count=2, text="How satisfied are you with onboarding?")
        with patch("app.surveys.services.generation.urlopen", return_value=FakeResponse(provider_body(wrong_count))):
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["status"], "invalid")
        wrong_type = valid_proposal(count=1, text="How satisfied are you with onboarding?")
        wrong_type["sections"][0]["questions"][0]["question_type"] = "rating"
        wrong_type["sections"][0]["questions"][0]["validation_rules"] = {"min": 1, "max": 5}
        with patch("app.surveys.services.generation.urlopen", return_value=FakeResponse(provider_body(wrong_type))):
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["status"], "invalid")

    @override_settings(**PROVIDER)
    def test_legacy_shape_still_works(self):
        with patch("app.surveys.services.generation.urlopen", return_value=FakeResponse(provider_body(valid_proposal(text="How satisfied are you with onboarding today?")))):
            response = self.client.post(self.gen_url, {"goal": "Onboarding feedback", "language": "en", "count": 1}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("proposal", response.data)


class AlternativesAndCancelTests(GenerationFixture):
    @override_settings(SURVEY_AI_PROVIDER="", SURVEY_AI_URL="", SURVEY_AI_MODEL="")
    def test_alternatives_unavailable_without_provider(self):
        response = self.client.post(self.alternatives_url, {"item": valid_question(), "brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503, response.data)
        self.assertEqual(response.data["status"], "unavailable")
        self.assertEqual(response.data["alternatives"], [])
        self.assertNotIn("How", json.dumps(response.data.get("alternatives", [])))

    @override_settings(**PROVIDER)
    def test_alternatives_from_provider(self):
        body = json.dumps({"message": {"content": json.dumps({"alternatives": ["How was your first month?", "How was your first month?", "What helped you in your first month?"]})}}).encode()
        with patch("app.surveys.services.generation.urlopen", return_value=FakeResponse(body)):
            response = self.client.post(self.alternatives_url, {"item": valid_question(), "brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["alternatives"], ["How was your first month?", "What helped you in your first month?"])

    def test_cancel_flag_set_and_cleared(self):
        response = self.client.post(self.cancel_url, {}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["cancelled"])
        self.assertTrue(generation.is_cancelled(self.user.pk, self.survey.pk))
        response = self.client.post(self.cancel_url, {"cancelled": False}, format="json")
        self.assertFalse(response.data["cancelled"])

    @override_settings(**PROVIDER)
    def test_cancel_before_provider_call_skips_provider(self):
        generation.request_cancel(self.user.pk, self.survey.pk)
        with patch("app.surveys.services.generation.urlopen") as mocked:
            response = self.client.post(self.gen_url, {"brief": self.brief}, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.data.get("cancelled"))
        mocked.assert_not_called()


class ApplyGeneratedTests(GenerationFixture):
    def test_apply_reviewed_proposal_keeps_existing_and_bumps_revision(self):
        initial_revision = Survey.objects.get(pk=self.survey.pk).revision
        edited = valid_proposal(count=2, text="How clear was the onboarding session?")
        edited["sections"][0]["questions"] = edited["sections"][0]["questions"][:1]
        edited["sections"][0]["questions"][0]["question_text"] = "How clear was the onboarding session?"
        response = self.client.post(self.apply_url, {"proposal": edited}, format="json", HTTP_IF_MATCH=f'"{initial_revision}"')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(Question.objects.filter(pk=self.score.pk).exists())
        self.assertEqual(Section.objects.filter(survey=self.survey).count(), 2)
        self.assertEqual(Survey.objects.get(pk=self.survey.pk).revision, initial_revision + 1)
        created = Section.objects.filter(survey=self.survey).order_by('-order').first()
        self.assertEqual(created.questions.get().question_text, "How clear was the onboarding session?")

    def test_apply_accepts_array_shape(self):
        response = self.client.post(self.apply_url, {"proposal": [valid_question("How clear was the onboarding session?")]}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Question.objects.filter(section__survey=self.survey).count(), 2)

    def test_apply_is_atomic_on_invalid_item(self):
        before = Question.objects.count()
        bad = valid_proposal(count=2, text="How clear was the onboarding session?")
        bad["sections"][0]["questions"][1]["question_type"] = "single_choice"
        response = self.client.post(self.apply_url, {"proposal": bad}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Question.objects.count(), before)
        self.assertEqual(Section.objects.filter(survey=self.survey).count(), 1)

    def test_stale_if_match_returns_409(self):
        response = self.client.post(self.apply_url, {"proposal": valid_proposal(text="How clear was the onboarding session?")}, format="json", HTTP_IF_MATCH='"999"')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(Section.objects.filter(survey=self.survey).count(), 1)
