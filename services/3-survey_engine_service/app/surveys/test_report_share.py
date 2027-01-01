from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Answer, SharedReport, Submission
from .test_authoring import AuthoringFixture


class ReportSharingTests(AuthoringFixture, TestCase):
    def test_cursor_reaches_older_live_links_even_after_concurrent_insert(self):
        from .apis.report_share import digest
        endpoint = self.url + 'report-shares/'
        now = timezone.now()
        token = 'a' * 43
        old = SharedReport.objects.create(
            survey=self.survey, token_digest=digest(token), snapshot={'title': 'Old'},
            release_at=now, expires_at=now + timedelta(days=1))
        SharedReport.objects.bulk_create([
            SharedReport(survey=self.survey, token_digest=digest(str(i)), snapshot={},
                         release_at=now, expires_at=now + timedelta(days=1))
            for i in range(100)
        ])
        self.assertEqual(len(self.client.get(endpoint).data), 100)
        first = self.client.get(endpoint, {'limit': 100, 'state': 'active'}).data
        self.assertEqual(first['next_before'], first['results'][-1]['id'])
        SharedReport.objects.create(
            survey=self.survey, token_digest=digest('new'), snapshot={},
            release_at=now, expires_at=now + timedelta(days=1))
        last = self.client.get(endpoint, {'before': first['next_before'], 'state': 'active'}).data
        self.assertIsNone(last['next_before'])
        self.assertEqual([row['id'] for row in last['results']], [old.pk])
        self.assertNotIn('token_digest', last['results'][0])
        self.assertNotIn('snapshot', last['results'][0])
        visitor = APIClient()
        public = '/api/v1/survey/shared-report/'
        self.assertEqual(visitor.post(public, {'token': token}, format='json').status_code, 200)
        self.assertEqual(self.client.delete(endpoint + f'{old.pk}/').status_code, 204)
        self.assertEqual(visitor.post(public, {'token': token}, format='json').status_code, 404)
        revoked = self.client.get(endpoint, {'state': 'revoked'}).data
        self.assertEqual([row['id'] for row in revoked['results']], [old.pk])

    def test_release_filters_and_query_validation(self):
        endpoint = self.url + 'report-shares/'
        now = timezone.now()
        for state, start, end in [('expired', -2, -1), ('scheduled', 1, 2), ('active', -1, 1)]:
            row = SharedReport.objects.create(
                survey=self.survey, token_digest=state, snapshot={},
                release_at=now + timedelta(days=start), expires_at=now + timedelta(days=end))
            result = self.client.get(endpoint, {'state': state})
            self.assertEqual([item['id'] for item in result.data['results']], [row.pk])
        for params in ({'limit': 0}, {'limit': 101}, {'state': 'private'}, {'before': 2 ** 63}):
            self.assertEqual(self.client.get(endpoint, params).status_code, 400)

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
