from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from .services.distribution_service import web_origin


class WebOriginTests(SimpleTestCase):
    def test_external_links(self):
        for url in ('http://survey.example.com', 'https://localhost', 'https://127.0.0.1',
                    'https://[::1]', 'https://192.168.1.1', 'https://internal.local',
                    'https://name@survey.example.com', 'https://survey.example.com/path',
                    'https://survey.example.com?key=value', 'https://survey.example.com:99000'):
            with self.subTest(url=url), self.settings(SURVEY_WEB_URL=url, DEBUG=False):
                with self.assertRaises(ValidationError):
                    web_origin()
        with self.settings(SURVEY_WEB_URL='https://survey.example.com:443/', DEBUG=False):
            self.assertEqual(web_origin(), 'https://survey.example.com:443')

    def test_local_development(self):
        with self.settings(SURVEY_WEB_URL='http://localhost:3000', DEBUG=True):
            self.assertEqual(web_origin(), 'http://localhost:3000')
