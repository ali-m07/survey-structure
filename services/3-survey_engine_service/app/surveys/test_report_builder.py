from django.test import TestCase

from .models import Answer, Submission
from .test_authoring import AuthoringFixture


class ReportBuilderTests(AuthoringFixture, TestCase):
    def test_report_brand_is_persisted_validated_and_exported(self):
        endpoint = self.url + 'report-brand/'
        self.assertEqual(self.client.get(endpoint).json()['accent'], '#5A427A')
        brand = {'name': 'پژوهش', 'subtitle': 'Quarterly feedback', 'accent': '#1122ff'}
        response = self.client.patch(endpoint, brand, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.json()['accent'], '#1122FF')
        self.assertEqual(self.client.patch(endpoint, {'accent': 'url(unsafe)'}, format='json').status_code, 400)
        brand['accent'] = '#1122FF'
        self.assertEqual(self.client.get(self.url + 'export/', {'format': 'summary'}).json()['brand'], brand)

    def test_json_dictionary_and_widget_summary(self):
        submission = Submission.objects.create(survey=self.survey, revision=1)
        Answer.objects.create(submission=submission, question=self.score, answer_value=9)
        endpoint = self.url + 'export/'
        response = self.client.get(endpoint, {'format': 'json'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['responses'][0]['answers'][str(self.score.pk)]['value'], 9)
        dictionary = self.client.get(endpoint, {'format': 'dictionary'}).json()
        self.assertEqual(dictionary['questions'][0]['id'], self.score.pk)
        self.assertNotIn('responses', dictionary)
        summary = self.client.get(endpoint, {'format': 'summary', 'widgets': ''}).json()
        self.assertEqual(summary['total_responses'], 1)
        self.assertEqual(summary['questions'], [])
        summary = self.client.get(endpoint, {'format': 'summary', 'widgets': str(self.score.pk),
                                             'start': '2029-01-01'}).json()
        self.assertEqual(summary['questions'][0]['id'], self.score.pk)
        self.assertEqual(summary['total_responses'], 0)
