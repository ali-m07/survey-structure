from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import CompetencyFramework, CycleSubject, EvaluationCycle, Membership, ScoreRun


class ReportReleaseTests(TestCase):
    def test_reopening_requires_new_score_and_approval(self):
        user = User.objects.create_user(username='owner')
        Membership.objects.create(user=user, tenant_id='org', role='admin')
        client = APIClient()
        client.force_authenticate(user)
        framework = CompetencyFramework.objects.create(tenant_id='org', name='Test')
        cycle = EvaluationCycle.objects.create(tenant_id='org', framework=framework, status='review')
        subject = CycleSubject.objects.create(cycle=cycle, name='Employee', email='a@example.org')
        ScoreRun.objects.create(cycle=cycle, version=1, results={})
        root = '/api/v1/survey/evaluation/'
        base = f'{root}cycles/{cycle.pk}/'
        release = f'{base}subjects/{subject.pk}/release/'
        approve = base + 'approve/'
        self.assertEqual(client.post(release).status_code, 409)
        self.assertEqual(client.post(approve, {'version': 1}, format='json').status_code, 200)
        self.assertEqual(client.post(release).status_code, 201)
        self.assertEqual(client.post(base + 'reopen/', {'reason':'Correction'}, format='json').status_code, 200)
        self.assertFalse(cycle.releases.get().active)
        self.assertEqual(client.get(base + 'results/').status_code, 404)
        self.assertEqual(client.get(f'{root}reports/{subject.pk}/?preview=1').status_code, 404)
        self.assertEqual(client.post(release).status_code, 409)
        self.assertEqual(client.post(base + 'close/').status_code, 200)
        self.assertEqual(client.get(base + 'results/').status_code, 404)
        self.assertEqual(client.post(base + 'score/').status_code, 201)
        self.assertEqual(client.post(approve, {'version':1}, format='json').status_code, 409)
        self.assertEqual(client.post(release).status_code, 409)
        self.assertEqual(client.post(approve, {'version':2}, format='json').status_code, 200)
        self.assertEqual(client.post(release).status_code, 201)
