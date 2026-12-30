from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from .models import AuditEvent, CompetencyFramework, EvaluationCycle
from .services.cycle_schedule import activate_scheduled_cycles
from .test_authoring import AuthoringFixture


class CycleLifecycleTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.cycle = EvaluationCycle.objects.create(
            tenant_id=self.survey.tenant_id, name='Cycle',
            framework=CompetencyFramework.objects.create(tenant_id=self.survey.tenant_id, name='Test'),
        )
        self.base = f'/api/v1/survey/evaluation/cycles/{self.cycle.pk}/'

    def transition(self, operation, status):
        response = self.client.post(self.base + f'lifecycle/{operation}/', {'reason': 'Planning'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], status)

    def test_cycle_administration_list_requires_publish_permission(self):
        endpoint = '/api/v1/survey/evaluation/cycles/'
        self.assertEqual(self.client.get(endpoint).status_code, 200)
        self.member.role = 'viewer'
        self.member.save(update_fields=['role'])
        self.assertEqual(self.client.get(endpoint).status_code, 403)

    def test_schedule_pause_resume_and_cancel(self):
        self.transition('nominate', 'nomination')
        self.transition('accept_nominations', 'approval')
        start = timezone.now() + timedelta(days=1)
        result = self.client.post(self.base + 'launch/', {'starts_at': start.isoformat()}, format='json')
        self.assertEqual(result.data['status'], 'scheduled')
        activate_scheduled_cycles()
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, 'scheduled')
        self.cycle.starts_at = timezone.now() - timedelta(seconds=1)
        self.cycle.save(update_fields=['starts_at'])
        activate_scheduled_cycles()
        self.transition('pause', 'paused')
        self.transition('resume', 'open')
        self.transition('cancel', 'cancelled')
        rejected = self.client.post(self.base + 'lifecycle/resume/', {'reason': 'Retry'}, format='json')
        self.assertEqual(rejected.status_code, 409)
        self.assertTrue(AuditEvent.objects.filter(action='evaluation.cycle.cancel', object_id=str(self.cycle.pk)).exists())
