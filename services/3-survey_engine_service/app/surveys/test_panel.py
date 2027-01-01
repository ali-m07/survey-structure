"""Research panel tests (X-11): consent, screening, sampling, points, fraud."""
from io import BytesIO

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import Membership, OutboxEvent, PanelFraudFlag, PanelInvitationLog, PanelMember, Survey
from .services import panel as service

PANEL = '/api/v1/survey/panel'


class PanelFixture:
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('panel-admin')
        self.member = Membership.objects.create(user=self.user, tenant_id='a', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def panel_member(self, email='panelist@example.com', **kwargs):
        return PanelMember.objects.create(tenant_id='a', email=email, **kwargs)


class ConsentTests(PanelFixture, TestCase):
    def test_consent_required_before_send(self):
        person = self.panel_member()
        response = self.client.post(f'{PANEL}/members/{person.pk}/invite/', {}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('consent', response.data)
        self.assertEqual(OutboxEvent.objects.count(), 0)

    def test_revoke_before_send_refuses_the_enqueue(self):
        person = self.panel_member()
        self.client.post(f'{PANEL}/members/{person.pk}/consent/',
                         {'version': 'v1', 'purpose': 'satisfaction research'}, format='json')
        self.client.post(f'{PANEL}/members/{person.pk}/consent/',
                        {'action': 'revoke', 'reason': 'changed mind'}, format='json')
        person.refresh_from_db()
        self.assertEqual(person.status, 'opted_out')
        response = self.client.post(f'{PANEL}/members/{person.pk}/invite/', {}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(OutboxEvent.objects.count(), 0)

    def test_optout_blocks_sends_and_sampling(self):
        person = self.panel_member()
        service.grant_consent(person, 'v1', 'research')
        service.revoke_consent(person, 'member request')
        response = self.client.post(f'{PANEL}/members/{person.pk}/invite/', {}, format='json')
        self.assertEqual(response.status_code, 400)
        segment = self._segment()
        result = service.stratified_sample([segment], 5, 'seed-1')
        self.assertEqual(result['draws'][0]['member_ids'], [])
        self.assertEqual(result['shortfall'], {str(segment.pk): 5})

    def _segment(self):
        from .models import PanelSegment
        return PanelSegment.objects.create(tenant_id='a', name='everyone', rules=[])

    def test_grant_after_optout_revives_membership(self):
        person = self.panel_member()
        service.grant_consent(person, 'v1', 'research')
        service.revoke_consent(person, 'done')
        service.grant_consent(person, 'v2', 'research')
        person.refresh_from_db()
        self.assertEqual(person.status, 'active')
        self.assertIsNone(person.consent['revoked_at'])
        self.assertEqual(person.consent['version'], 'v2')


class ScreeningTests(PanelFixture, TestCase):
    def _rules(self, **profile):
        person = self.panel_member(profile=profile)
        return person

    def test_eq_in_gte_lte_rules(self):
        person = self._rules(city='Tehran', age='35', tenure=4, plan='gold')
        self.assertTrue(service.screen(person, [{'key': 'city', 'op': 'eq', 'values': ['Tehran']}]))
        self.assertFalse(service.screen(person, [{'key': 'city', 'op': 'eq', 'values': ['Shiraz']}]))
        self.assertTrue(service.screen(person, [{'key': 'plan', 'op': 'in', 'values': ['gold', 'silver']}]))
        self.assertFalse(service.screen(person, [{'key': 'plan', 'op': 'in', 'values': ['bronze']}]))
        self.assertTrue(service.screen(person, [{'key': 'age', 'op': 'gte', 'values': [30]}]))
        self.assertFalse(service.screen(person, [{'key': 'age', 'op': 'gte', 'values': [40]}]))
        self.assertTrue(service.screen(person, [{'key': 'tenure', 'op': 'lte', 'values': [5]}]))
        self.assertFalse(service.screen(person, [{'key': 'tenure', 'op': 'lte', 'values': [3]}]))
        # Missing profile key fails the rule.
        self.assertFalse(service.screen(person, [{'key': 'missing', 'op': 'eq', 'values': ['x']}]))

    def test_invalid_rules_rejected_on_write(self):
        from rest_framework.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            service.validate_rules([{'key': 'city', 'op': 'between', 'values': [1]}])
        with self.assertRaises(ValidationError):
            service.validate_rules([{'key': 'city', 'op': 'eq'}])
        cleaned = service.validate_rules([{'key': 'city', 'op': 'eq', 'values': ['Tehran']}])
        self.assertEqual(cleaned, [{'key': 'city', 'op': 'eq', 'values': ['Tehran']}])

    def test_profile_bounds_enforced(self):
        from rest_framework.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            service.validate_profile({f'k{i}': 'v' for i in range(21)})
        with self.assertRaises(ValidationError):
            service.validate_profile({'city': 'x' * 201})
        self.assertEqual(service.validate_profile({'city': 'Tehran'}), {'city': 'Tehran'})


class SamplingTests(PanelFixture, TestCase):
    def _seed_members(self, count=6):
        from .models import PanelSegment
        segment = PanelSegment.objects.create(
            tenant_id='a', name='adults',
            rules=[{'key': 'age', 'op': 'gte', 'values': [30]}])
        for index in range(count):
            person = self.panel_member(email=f'p{index}@example.com', profile={'age': 30 + index})
            service.grant_consent(person, 'v1', 'research')
        return segment

    def test_same_seed_draws_the_same_members(self):
        segment = self._seed_members()
        first = service.stratified_sample([segment], 3, 'seed-42')
        second = service.stratified_sample([segment], 3, 'seed-42')
        self.assertNotEqual(first['draws'][0]['member_ids'], [])
        self.assertEqual(first['draws'][0]['member_ids'], second['draws'][0]['member_ids'])
        other = service.stratified_sample([segment], 3, 'seed-43')
        self.assertNotEqual(first['draws'][0]['member_ids'], other['draws'][0]['member_ids'])

    def test_shortfall_warning_and_draw_recorded(self):
        from .models import PanelSampleDraw
        segment = self._seed_members(count=2)
        result = service.stratified_sample([segment], 5, 'seed-7', reason='quarterly wave')
        self.assertEqual(result['draws'][0]['drawn'], 2)
        self.assertEqual(result['shortfall'], {str(segment.pk): 3})
        draw = PanelSampleDraw.objects.get()
        self.assertEqual(draw.seed, 'seed-7')
        self.assertEqual(draw.reason, 'quarterly wave')
        self.assertEqual(len(draw.member_ids), 2)

    def test_endpoint_records_draw_and_warns(self):
        segment = self._seed_members(count=2)
        response = self.client.post(
            f'{PANEL}/segments/{segment.pk}/sample/',
            {'per_segment_count': 5, 'seed': 'seed-9'}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['shortfall'], {str(segment.pk): 3})
        self.assertEqual(len(response.data['draws'][0]['member_ids']), 2)

    def test_opted_out_members_are_not_candidates(self):
        segment = self._seed_members(count=3)
        person = PanelMember.objects.filter(tenant_id='a').first()
        service.revoke_consent(person, 'left the panel')
        result = service.stratified_sample([segment], 3, 'seed-1')
        self.assertNotIn(person.pk, result['draws'][0]['member_ids'])


class ContactCapTests(PanelFixture, TestCase):
    def test_caps_enforced(self):
        person = self.panel_member()
        service.grant_consent(person, 'v1', 'research')
        for _ in range(service.MONTHLY_CONTACT_CAP):
            response = self.client.post(f'{PANEL}/members/{person.pk}/invite/',
                                        {'kind': 'reminder'}, format='json')
            self.assertEqual(response.status_code, 201, response.data)
        refused = self.client.post(f'{PANEL}/members/{person.pk}/invite/',
                                   {'kind': 'reminder'}, format='json')
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn('contact_cap', refused.data)
        self.assertEqual(PanelInvitationLog.objects.count(), service.MONTHLY_CONTACT_CAP)
        self.assertEqual(OutboxEvent.objects.filter(channel='email').count(),
                         service.MONTHLY_CONTACT_CAP)


class PointsLedgerTests(PanelFixture, TestCase):
    def test_double_award_credits_once(self):
        person = self.panel_member()
        first = self.client.post(f'{PANEL}/members/{person.pk}/points/',
                                 {'entry_key': 'award:1:2:3', 'delta': 10}, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        retry = self.client.post(f'{PANEL}/members/{person.pk}/points/',
                                 {'entry_key': 'award:1:2:3', 'delta': 10}, format='json')
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertFalse(retry.data['created'])
        self.assertEqual(str(service.member_balance(person)), '10.00')
        self.assertEqual(person.ledger.count(), 1)

    def test_reversal_compensates_exactly_once(self):
        person = self.panel_member()
        service.award_points(person, 'award:1:2:3', 25)
        first = self.client.post(f'{PANEL}/members/{person.pk}/points/reverse/',
                                 {'entry_key': 'award:1:2:3', 'reason': 'bad data'}, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        retry = self.client.post(f'{PANEL}/members/{person.pk}/points/reverse/',
                                 {'entry_key': 'award:1:2:3'}, format='json')
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertFalse(retry.data['created'])
        self.assertEqual(str(service.member_balance(person)), '0.00')
        self.assertEqual(person.ledger.count(), 2)
        original = person.ledger.get(entry_key='award:1:2:3')
        self.assertEqual(str(original.delta), '25.00')
        self.assertEqual(original.kind, 'award')

    def test_unknown_reversal_target_rejected(self):
        person = self.panel_member()
        response = self.client.post(f'{PANEL}/members/{person.pk}/points/reverse/',
                                    {'entry_key': 'nope'}, format='json')
        self.assertEqual(response.status_code, 400, response.data)


class FraudTests(PanelFixture, TestCase):
    def test_duplicate_campaign_overlap_raises_flag_not_suspension(self):
        person = self.panel_member()
        service.grant_consent(person, 'v1', 'research')
        survey = Survey.objects.create(title='S', tenant_id='a')
        first = self.client.post(f'{PANEL}/members/{person.pk}/invite/',
                                 {'survey': survey.pk, 'campaign': 'wave-a'}, format='json')
        self.assertEqual(first.status_code, 201, first.data)
        second = self.client.post(f'{PANEL}/members/{person.pk}/invite/',
                                  {'survey': survey.pk, 'campaign': 'wave-b'}, format='json')
        self.assertEqual(second.status_code, 201, second.data)
        person.refresh_from_db()
        self.assertEqual(person.status, 'active')
        flag = PanelFraudFlag.objects.get()
        self.assertEqual(flag.reason, 'duplicate_participation')
        self.assertEqual(flag.status, 'open')
        # The same overlap does not raise a second open flag.
        self.client.post(f'{PANEL}/members/{person.pk}/invite/',
                         {'survey': survey.pk, 'campaign': 'wave-c'}, format='json')
        self.assertEqual(PanelFraudFlag.objects.count(), 1)
        # Review resolution is idempotent.
        response = self.client.post(f'{PANEL}/fraud-flags/{flag.pk}/resolve/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'reviewed')

    def test_fraud_flag_listing_and_filters(self):
        person = self.panel_member()
        PanelFraudFlag.objects.create(member=person, reason='duplicate_participation')
        response = self.client.get(f'{PANEL}/fraud-flags/', {'status': 'open'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)
        empty = self.client.get(f'{PANEL}/fraud-flags/', {'status': 'reviewed'})
        self.assertEqual(empty.data['count'], 0)


class MemberCrudTests(PanelFixture, TestCase):
    def test_create_list_update_and_tenant_isolation(self):
        response = self.client.post(f'{PANEL}/members/',
                                    {'email': 'x@example.com', 'profile': {'city': 'Tehran'}},
                                    format='json')
        self.assertEqual(response.status_code, 201, response.data)
        listing = self.client.get(f'{PANEL}/members/')
        self.assertEqual(listing.data['count'], 1)
        self.assertEqual(listing.data['results'][0]['points'], '0.00')
        other = User.objects.create_user('panel-b')
        Membership.objects.create(user=other, tenant_id='b', role='admin')
        client_b = APIClient()
        client_b.force_authenticate(other)
        self.assertEqual(client_b.get(f'{PANEL}/members/').data['count'], 0)
        self.assertEqual(client_b.get(f'{PANEL}/members/{response.data["id"]}/').status_code, 404)
        self.assertEqual(client_b.post(f'{PANEL}/members/{response.data["id"]}/points/',
                                       {'entry_key': 'k', 'delta': 1}, format='json').status_code, 404)

    def test_invalid_profile_and_email_rejected(self):
        response = self.client.post(f'{PANEL}/members/',
                                    {'email': 'not-an-email', 'profile': {}}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        response = self.client.post(f'{PANEL}/members/',
                                    {'email': 'ok@example.com', 'profile': {'city': 'x' * 201}},
                                    format='json')
        self.assertEqual(response.status_code, 400, response.data)

    def test_csv_import_preview_is_non_mutating(self):
        csv_data = b'email,display_name\na@example.com,A\na@example.com,B\nbad,B\n'
        preview = self.client.post(f'{PANEL}/members/import/preview/',
                                    {'file': BytesIO(csv_data)}, format='multipart')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['valid'], 1)
        self.assertEqual(preview.data['duplicates'], 1)
        self.assertEqual(preview.data['invalid'], 1)
        self.assertEqual(preview.data['new'], 1)
        self.assertEqual(PanelMember.objects.count(), 0)
        commit = self.client.post(f'{PANEL}/members/import/',
                                  {'file': BytesIO(csv_data)}, format='multipart')
        self.assertEqual(commit.status_code, 200, commit.data)
        self.assertEqual(commit.data['created'], 1)
        self.assertEqual(PanelMember.objects.count(), 1)

    def test_invitation_log_listing(self):
        person = self.panel_member()
        service.grant_consent(person, 'v1', 'research')
        survey = Survey.objects.create(title='S', tenant_id='a')
        self.client.post(f'{PANEL}/members/{person.pk}/invite/', {'survey': survey.pk}, format='json')
        response = self.client.get(f'{PANEL}/invitations/', {'member': person.pk})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['survey'], survey.pk)
