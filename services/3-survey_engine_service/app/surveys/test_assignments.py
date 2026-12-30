from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AuditEvent, CycleAssignment, EvaluationCycle
from .test_evaluation_api import EVAL, EvaluationVerticalFixture


class AssignmentTests(EvaluationVerticalFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.guest = APIClient()
        framework = self.make_framework().data
        self.answers = {str(b['id']): 4 for b in framework['competencies'][0]['behaviors']}
        cycle = self.make_cycle(framework['id']).data
        self.pk = cycle['id']
        subject = self.add_subject(self.pk).data
        group = next(g for g in cycle['groups'] if g['kind'] == 'manager')
        item = self.add_assignment(self.pk, subject['id'], group['id'], rater_email='r@example.org').data
        self.item = CycleAssignment.objects.get(pk=item['id'])
        self.task = EVAL + 'tasks/' + item['token'] + '/'
        self.base = EVAL + f'cycles/{self.pk}/'
        self.revoke = self.base + f"assignments/{item['id']}/revoke/"

    def launch(self):
        self.assertEqual(self.lead_client.post(self.base + 'launch/').status_code, 200)

    def test_scanner_start_and_final(self):
        self.assertEqual(self.guest.get(self.task).status_code, 410)
        self.launch()
        self.guest.head(self.task)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'invited')
        for _ in range(2):
            self.assertEqual(self.guest.get(self.task).data['status'], 'seen')
        for _ in range(2):
            self.assertEqual(self.guest.post(self.task + 'start/').data['status'], 'in_progress')
        self.assertEqual(self.guest.post(self.task + 'submit/', {'answers': self.answers}, format='json').status_code, 201)
        self.assertEqual(self.guest.post(self.task + 'start/').status_code, 409)
        self.assertEqual(self.lead_client.post(self.revoke).status_code, 409)
        self.item.refresh_from_db()
        self.assertLessEqual(self.item.opened_at, self.item.started_at)
        self.assertLessEqual(self.item.started_at, self.item.submitted_at)
        events = AuditEvent.objects.filter(action__startswith='evaluation.assignment.', user=None)
        self.assertEqual([e.detail['status'] for e in events.order_by('pk')], ['seen','in_progress','submitted'])
        self.assertFalse(events.exclude(tenant_id='a').exists())

    def test_revoke_is_restricted_and_terminal(self):
        self.launch()
        self.assertEqual(self.viewer_client.post(self.revoke).status_code, 403)
        self.assertEqual(self.outsider_client.post(self.revoke).status_code, 404)
        for _ in range(2):
            self.assertEqual(self.lead_client.post(self.revoke).status_code, 200)
        for action in ('start/', 'submit/', 'decline/'):
            self.assertEqual(self.guest.post(self.task + action).status_code, 410)
        self.assertEqual(AuditEvent.objects.filter(action='evaluation.assignment.revoked', user=self.lead).count(), 1)

    def test_expire_pending_on_close(self):
        self.launch()
        self.assertEqual(self.lead_client.post(self.base + 'close/').status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'expired')

    def test_deadline_and_decline_are_terminal(self):
        self.launch()
        EvaluationCycle.objects.filter(pk=self.pk).update(ends_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.guest.post(self.task + 'start/').status_code, 410)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'expired')

    def test_declined_is_not_overwritten_on_close(self):
        self.launch()
        self.guest.post(self.task + 'decline/', {'reason':'Private'}, format='json')
        self.assertEqual(self.guest.post(self.task + 'start/').status_code, 409)
        self.lead_client.post(self.base + 'close/')
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'declined')
        event = AuditEvent.objects.get(action='evaluation.assignment.declined')
        self.assertNotIn('Private', str(event.detail))
