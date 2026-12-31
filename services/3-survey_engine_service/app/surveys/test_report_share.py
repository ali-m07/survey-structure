from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Answer, SharedReport, Submission
from .test_authoring import AuthoringFixture


class ReportSharingTests(AuthoringFixture, TestCase):
    def test_scheduled_aggregate_snapshot_and_revocation(self):
        now = timezone.now()
        endpoint = self.url + 'report-shares/'
        window = {'release_at': (now + timedelta(hours=1)).isoformat(),
                  'expires_at': (now + timedelta(days=1)).isoformat()}
        self.assertEqual(self.client.post(endpoint, window, format='json').status_code, 400)
        for score in (1, 2, 3, 4, 5):
            submission = Submission.objects.create(survey=self.survey)
            Answer.objects.create(submission=submission, question=self.score, answer_value=score)
        created = self.client.post(endpoint, window, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        token = created.data['token']
        row = SharedReport.objects.get(pk=created.data['id'])
        self.assertNotEqual(row.token_digest, token)
        self.assertNotIn(token, str(self.client.get(endpoint).data))
        visitor = APIClient()
        url = '/api/v1/survey/shared-report/'
        self.assertEqual(visitor.post(url, {'token': token}, format='json').status_code, 404)
        SharedReport.objects.filter(pk=row.pk).update(release_at=now)
        public = visitor.post(url, {'token': token}, format='json')
        self.assertEqual(public.status_code, 200, public.data)
        self.assertEqual(public['Cache-Control'], 'no-store')
        self.assertEqual(public.data['total_responses'], 5)
        self.assertEqual(public.data['questions'][0]['average'], 3)
        self.assertNotIn('distribution', public.data['questions'][0])
        SharedReport.objects.filter(pk=row.pk).update(expires_at=now)
        self.assertEqual(visitor.post(url, {'token': token}, format='json').status_code, 404)
        SharedReport.objects.filter(pk=row.pk).update(expires_at=now + timedelta(days=1))
        self.assertEqual(self.client.delete(endpoint + f'{row.pk}/').status_code, 204)
        self.assertEqual(visitor.post(url, {'token': token}, format='json').status_code, 404)
