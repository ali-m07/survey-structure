from django.test import TestCase

from .models import CycleAssignment, CycleGroup, DirectoryPerson
from .test_evaluation_api import EvaluationVerticalFixture


class DirectoryRelationshipTests(EvaluationVerticalFixture, TestCase):
    def test_directory_assignment_is_scoped_and_deduplicated(self):
        framework = self.make_framework().data
        cycle = self.make_cycle(framework['id']).data
        subject = self.add_subject(cycle['id']).data
        manager = next(group for group in cycle['groups'] if group['kind'] == 'manager')
        peer = CycleGroup.objects.create(cycle_id=cycle['id'], kind='peer', name='Peers')
        DirectoryPerson.objects.create(tenant_id='b', external_id='other',
                                       profile={'email':'other@example.org', 'name':'Other'})
        DirectoryPerson.objects.create(tenant_id='a', external_id='direct',
                                       profile={'email':'manager@example.org', 'name':'Manager'})
        def assign(group, **identity):
            return self.add_assignment(cycle['id'], subject['id'], group, **identity)
        self.assertEqual(assign(manager['id'], directory_rater='other').status_code, 400)
        response = assign(manager['id'], directory_rater='direct')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(CycleAssignment.objects.get(pk=response.data['id']).rater_name, 'Manager')
        conflict = assign(peer.pk, rater_email='MANAGER@example.org')
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.data['assignment'], response.data['id'])
        resolved = assign(peer.pk, directory_rater='direct', replace_assignment=conflict.data['assignment'])
        self.assertEqual(resolved.status_code, 201, resolved.data)
        self.assertFalse(CycleAssignment.objects.filter(pk=response.data['id']).exists())
        self.assertEqual(assign(peer.pk, rater_email='subject2@example.org').status_code, 400)
