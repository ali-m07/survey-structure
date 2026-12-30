from django.test import TestCase
from rest_framework.test import APIClient

from .test_authoring import AuthoringFixture


class EmbedOriginTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.member.role = 'admin'
        self.member.save()
        self.survey.status = 'active'
        self.survey.save()
        self.public = f'/api/v1/survey/public/surveys/{self.survey.pk}/'

    def test_active_survey_origins_update_without_new_revision(self):
        origins = ['https://portal.example.org', 'https://hr.example.org:8443']
        updated = self.client.patch(self.url + 'embed/', {'origins': origins}, format='json')
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(APIClient().get(self.public).data['settings']['embed_origins'], origins)
        before = self.survey.revision
        self.survey.refresh_from_db()
        self.assertEqual(self.survey.revision, before)

    def test_rejects_header_injection_and_unauthorized_change(self):
        for origin in ('https://*.example.org', 'http://example.org', 'https://example.org/path',
                       "https://example.org; script-src *", 'https://example.org:99999'):
            with self.subTest(origin=origin):
                updated = self.client.patch(self.url + 'embed/', {'origins': [origin]}, format='json')
                self.assertEqual(updated.status_code, 400)
        self.member.role = 'viewer'
        self.member.save()
        self.assertEqual(self.client.patch(self.url + 'embed/', {'origins': []}, format='json').status_code, 403)
