from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AuditEvent, Membership, Survey, Participant
from .panel_models import PanelMember
from .services.invite_codes import participant_for_token


ROOT = '/api/v1/survey/panel/'


class PanelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('admin')
        self.access = Membership.objects.create(user=self.admin, tenant_id='org', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.public = APIClient()
        self.survey = Survey.objects.create(tenant_id='org', title='test', status='active', published_revision=1)
        self.sample = f'surveys/{self.survey.pk}/sample/'

    def post(self, url, status=200, **kwargs):
        client = self.public if url == 'self/' else self.client
        result = client.post(ROOT + url, kwargs, format='json')
        self.assertEqual(result.status_code, status, result.content)
        return result.json()

    def invite(self, name='alice'):
        return self.post('members/', 201, email=name + '@example.org', consent_version='v1')

    def join(self, name='alice', city='a', category='staff'):
        invite = self.invite(name)
        self.post('self/', action='join', member_token=invite['member_token'],
                  consent=True, consent_version='v1', profile={'city': city, 'category': category})
        return invite

    def test_opt_in_profile_and_duplicate_guard(self):
        invited = self.invite()
        self.post('members/', 400, email='ALICE@example.org', consent_version='v1')
        token = invited['member_token']
        self.assertNotEqual(token, PanelMember.objects.get().token_digest)
        for consent, version in [(False, 'v1'), (True, 'v0'), ('true', 'v1')]:
            self.post('self/', 400, action='join', member_token=token, consent=consent, consent_version=version)
        self.assertEqual(self.post(self.sample, quotas={'all': 1})['available']['all'], 0)
        self.post('self/', action='join', member_token=token, consent=True, consent_version='v1')
        self.post('self/', action='profile', member_token=token, profile={'role': 'new'})
        self.assertEqual(PanelMember.objects.get().profile, {'role': 'new'})
        self.assertNotIn(token, str(list(AuditEvent.objects.values())))

    def test_stratified_sample_all_or_nothing_and_opt_out(self):
        a = self.join()
        self.join('b', city='b')
        self.join('c', city='b', category='other')
        options = dict(field='city', screen={'category': 'staff'}, quotas={'a': 1, 'b': 2})
        self.assertEqual(self.post(self.sample, **options)['available'], {'a': 1, 'b': 1})
        self.post(self.sample, 400, preview=False, **options)
        self.assertFalse(Participant.objects.exists())
        options['quotas']['b'] = 1
        invites = self.post(self.sample, preview=False, **options)['invitations']
        self.assertEqual(len(invites), 2)
        person = participant_for_token(self.survey, invites[0]['token'])
        self.assertEqual(person.email, 'alice@example.org')
        self.assertIsNone(person.token)
        self.assertEqual(self.post(self.sample, **options)['available'], {'a': 0, 'b': 0})
        self.post('self/', action='opt_out', member_token=a['member_token'])
        person.refresh_from_db()
        self.assertIsNotNone(person.revoked_at)
        self.assertIsNone(participant_for_token(self.survey, invites[0]['token']))
        rotated = self.client.post(f'/api/v1/survey/participants/{person.pk}/rotate/', {}, format='json')
        self.assertEqual(rotated.status_code, 400)
        self.post('self/', 404, action='profile', member_token=a['member_token'], profile={})

    def test_award_requires_completed_invitation_and_single_reversal(self):
        a = self.join()
        self.post(self.sample, quotas={'all': 1}, preview=False)
        url = ROOT + f"members/{a['id']}/"
        info = self.client.get(url).json()
        award = dict(invitation_id=info['history'][0]['id'], reason='participation', amount=10)
        ledger = f"members/{a['id']}/points/"
        self.post(ledger, 400, **award)
        Participant.objects.update(completed_at=timezone.now())
        entry = self.post(ledger, 201, **award)
        self.post(ledger, 400, **award)
        self.assertEqual(self.client.get(url).json()['points'], 10)
        self.assertEqual(self.client.patch(url, {'suspended': True, 'reason': 'fraud'},
                                           format='json').status_code, 200)
        reverse = dict(reversal_of=entry['id'], reason='fraud')
        self.post(ledger, 201, **reverse)
        self.post(ledger, 400, **reverse)
        updated = self.client.get(url).json()
        self.assertEqual(updated['points'], 0)
        self.assertEqual(updated['participations'], 1)
        self.assertEqual(len(updated['ledger']), 2)

    def test_tenant_permission_and_fraud_block(self):
        member = self.join()
        url = ROOT + f"members/{member['id']}/"
        self.assertEqual(self.client.patch(url, {'suspended': True, 'reason': 'duplicate'},
                                           format='json').status_code, 200)
        self.post(self.sample, 400, quotas={'all': 1}, preview=False)
        self.access.role = 'editor'
        self.access.save()
        self.assertEqual(self.client.get(ROOT + 'members/').status_code, 403)
        self.access.role = 'admin'
        self.access.tenant_id = 'other'
        self.access.save()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.post(self.sample, 404, quotas={'all': 1})
        self.assertEqual(self.client.get(ROOT + 'members/').json(), [])
