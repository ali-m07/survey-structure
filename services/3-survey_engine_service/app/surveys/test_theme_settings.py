from django.test import TestCase
from rest_framework.test import APIClient

from .test_authoring import AuthoringFixture

VALID_THEME = {
    "mode": "one_question",
    "palette": {"primary": "#0f766e", "background": "#fff", "accent": "#f59e0b", "text": "#111827"},
    "font": "vazirmatn",
    "spacing": "comfortable",
    "radius": 12,
    "logo_url": "https://cdn.example.org/logo.png",
    "show_progress": True,
    "show_back": False,
    "welcome_title": {"fa": "خوش آمدید", "en": "Welcome"},
    "completion_text": {"fa": "تمام شد"},
}


class ThemeSettingsTests(AuthoringFixture, TestCase):
    def patch_settings(self, **settings):
        return self.client.patch(self.url, {"settings": settings}, format="json")

    def test_valid_theme_is_accepted_and_exposed_publicly(self):
        response = self.patch_settings(theme=VALID_THEME, secret_internal="hidden")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["settings"]["theme"], VALID_THEME)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.settings["theme"], VALID_THEME)

        self.survey.status = "active"
        self.survey.save()
        public = APIClient().get(f"/api/v1/survey/public/surveys/{self.survey.pk}/")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.data["settings"]["theme"], VALID_THEME)
        self.assertNotIn("secret_internal", public.data["settings"])

    def test_invalid_theme_values_are_rejected(self):
        cases = [
            {"palette": {"primary": "red"}},
            {"palette": {"primary": "#12345"}},
            {"palette": {"primary": "#12"}},
            {"palette": {"primary": "#12345678"}},
            {"palette": {"unknown": "#123456"}},
            {"mode": "carousel"},
            {"font": "comic"},
            {"spacing": "dense"},
            {"radius": 25},
            {"radius": -1},
            {"radius": "4"},
            {"radius": True},
            {"show_progress": "yes"},
            {"logo_url": "javascript:alert(1)"},
            {"logo_url": "data:image/png;base64,AAAA"},
            {"logo_url": "/relative/logo.png"},
            {"logo_url": "https://example.org/" + "a" * 500},
            {"welcome_title": {"de": "Hallo"}},
            {"welcome_title": {"fa": "x" * 501}},
            {"welcome_title": "Plain string"},
            {"unknown_key": True},
            [],
            "compact",
        ]
        for theme in cases:
            with self.subTest(theme=theme):
                response = self.patch_settings(theme=theme)
                self.assertEqual(response.status_code, 400, response.data)
                self.survey.refresh_from_db()
                self.assertNotIn("theme", self.survey.settings)

    def test_logo_url_accepts_http_and_empty(self):
        for url in ("", "http://example.org/logo.svg", "https://example.org/logo.svg"):
            response = self.patch_settings(theme={"logo_url": url})
            self.assertEqual(response.status_code, 200, response.data)

    def test_partial_response_settings_are_validated(self):
        valid = {
            "enabled": True,
            "consent_text": {"fa": "رضایت", "en": "Consent"},
            "retention_hours": 24,
            "expiration_days": 14,
        }
        accepted = self.patch_settings(partial_responses=valid)
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(accepted.data["settings"]["partial_responses"], valid)
        self.assertEqual(self.patch_settings(partial_responses={"consent_text": "Plain text"}).status_code, 200)

        for invalid in (
            {"enabled": "yes"},
            {"retention_hours": 0},
            {"retention_hours": 721},
            {"retention_hours": 1.5},
            {"expiration_days": 0},
            {"expiration_days": 91},
            {"expiration_days": True},
            {"consent_text": "x" * 1001},
            {"consent_text": {"de": "Hallo"}},
            {"consent_text": 5},
            {"unknown": 1},
            [],
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.patch_settings(partial_responses=invalid).status_code, 400)
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.settings["partial_responses"], {"consent_text": "Plain text"})

    def test_partial_responses_exposed_publicly_with_theme(self):
        self.patch_settings(
            theme=VALID_THEME,
            partial_responses={"enabled": True, "consent_text": "Save progress"},
            reminders_enabled=True,
        )
        self.survey.refresh_from_db()
        self.survey.status = "active"
        self.survey.save()
        public = APIClient().get(f"/api/v1/survey/public/surveys/{self.survey.pk}/")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.data["settings"]["theme"], VALID_THEME)
        self.assertEqual(
            public.data["settings"]["partial_responses"],
            {"enabled": True, "consent_text": "Save progress"},
        )
        self.assertNotIn("reminders_enabled", public.data["settings"])
