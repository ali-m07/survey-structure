from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import (AuditEvent, CompetencyFramework, CycleSubject, EvaluationCycle,
                     Membership, ScoreRun, DevelopmentAction)


class ReportGrants(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.users = {}
        for name in ['lead', 'employee', 'manager', 'coach', 'other', 'foreign']:
            user = User.objects.create_user(username=name)
            Membership.objects.create(user=user, tenant_id='b' if name == 'foreign' else 'a',
                                      role='admin' if name in ('lead','other','employee') else 'viewer')
            self.users[name] = user
        cycle = EvaluationCycle.objects.create(tenant_id='a', status='approved',
            created_by_id=str(self.users['lead'].pk),
            framework=CompetencyFramework.objects.create(tenant_id='a', name='Test'))
        ScoreRun.objects.create(cycle=cycle, version=1, results={})
        subject = CycleSubject.objects.create(cycle=cycle, user=self.users['employee'], name='Test')
        DevelopmentAction.objects.create(subject=subject, title='Plan', private_note='sensitive')
        root = '/api/v1/survey/evaluation/'
        self.report = f'{root}reports/{subject.pk}/'
        self.actions = f'{root}subjects/{subject.pk}/actions/'
        self.base = f'{root}cycles/{cycle.pk}/subjects/{subject.pk}/'

    def login(self, name):
        self.client.force_authenticate(self.users[name])

    def release(self, audience, name):
        self.login('lead')
        return self.client.post(self.base + 'release/', {
            'audience': audience, 'recipient_user_id': self.users[name].pk}, format='json')

    def test_isolated_release_download_and_revocation(self):
        self.assertEqual(self.release('coach', 'foreign').status_code, 404)
        for name in ('coach', 'manager'):
            self.assertEqual(self.release(name, name).status_code, 201)
        for name in ('employee','other'):
            self.login(name)
            self.assertEqual(self.client.get(self.report + '?preview=1').status_code, 403)
            self.assertEqual(self.client.get(self.report).status_code, 403)
        self.login('coach')
        download = self.client.get(self.report + '?download=1')
        self.assertIn('attachment', download['Content-Disposition'])
        self.assertTrue(AuditEvent.objects.filter(action='evaluation.report.download').exists())
        self.login('lead')
        self.assertEqual(self.client.post(self.base+'revoke/', {'audience':'coach'}, format='json').status_code, 200)
        self.login('coach')
        self.assertEqual(self.client.get(self.report+'?download=1').status_code, 403)
        self.login('manager')
        self.assertEqual(self.client.get(self.report).status_code, 200)

    def test_private_notes_and_membership_removal(self):
        self.assertEqual(self.release('coach', 'coach').status_code, 201)
        self.login('other')
        self.assertEqual(self.client.get(self.actions).status_code, 403)
        self.login('employee')
        self.assertEqual(self.client.get(self.actions).data['results'][0]['private_note'], 'sensitive')
        self.login('coach')
        self.assertNotIn('private_note', self.client.get(self.actions).data['results'][0])
        Membership.objects.get(user=self.users['coach']).delete()
        Membership.objects.create(user=self.users['coach'], tenant_id='a')
        self.assertEqual(self.client.get(self.report).status_code, 403)
        self.assertEqual(self.client.get(self.actions).status_code, 403)
