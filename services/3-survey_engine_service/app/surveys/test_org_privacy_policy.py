"""C-7: organization-wide privacy policy coverage, floor enforcement and audit."""
from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from .models import AuditEvent, EvaluationCycle, OrganizationPrivacyPolicy
from .services.evaluation_scoring import score_cycle
from .test_evaluation_api import EVAL, EvaluationVerticalFixture

POLICY_URL = '/api/v1/survey/evaluation/org-policy/'


@override_settings(ROOT_URLCONF='app.surveys.test_urls')
class PrivacyPolicyCRUDTests(EvaluationVerticalFixture, TestCase):
    def test_defaults_and_read_require_membership_only(self):
        response = self.viewer_client.get(POLICY_URL)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {
            'min_group_size': 3, 'org_report_min': 5, 'self_included_in_others': False,
            'coverage_threshold': '0.600', 'version': 1, 'updated_at': None,
        })
        # A user with no membership anywhere cannot read the policy.
        loner = User.objects.create_user('loner')
        loner_client = self.api_client_for(loner)
        self.assertEqual(loner_client.get(POLICY_URL).status_code, 403)

    def test_put_requires_manage_members_and_audits(self):
        # Editor without manage_members cannot write.
        denied = self.lead_client.put(POLICY_URL, {'min_group_size': 5}, format='json')
        self.assertEqual(denied.status_code, 403, denied.data)

        old = self.admin_client.get(POLICY_URL).data
        updated = self.admin_client.put(POLICY_URL, {
            'min_group_size': 5, 'org_report_min': 8,
            'coverage_threshold': '0.750', 'self_included_in_others': False,
        }, format='json')
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data['min_group_size'], 5)
        self.assertEqual(updated.data['org_report_min'], 8)
        self.assertEqual(updated.data['coverage_threshold'], '0.750')
        self.assertEqual(updated.data['version'], 2)
        event = AuditEvent.objects.get(action='update.org_privacy_policy')
        self.assertEqual(event.tenant_id, 'a')
        self.assertEqual(event.detail['old']['min_group_size'], old['min_group_size'])
        self.assertEqual(event.detail['new']['org_report_min'], 8)
        self.assertEqual(event.detail['version'], 2)

    def test_bounds_and_unknown_fields(self):
        for body in ({'min_group_size': 0}, {'min_group_size': 11}, {'org_report_min': 0},
                     {'org_report_min': 21}, {'coverage_threshold': '1.5'},
                     {'coverage_threshold': '-0.1'}, {'self_included_in_others': 'yes'},
                     {'unknown': 1}, {}):
            with self.subTest(body=body):
                response = self.admin_client.put(POLICY_URL, body, format='json')
                self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(OrganizationPrivacyPolicy.objects.count(), 0)


@override_settings(ROOT_URLCONF='app.surveys.test_urls')
class PrivacyFloorTests(EvaluationVerticalFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.framework = self.make_framework().data

    def make_cycle_payload(self, **overrides):
        payload = {
            'name': 'Floor cycle', 'pattern': '360', 'framework': self.framework['id'],
            'groups': [
                {'kind': 'self', 'name': 'Self', 'weight': 0, 'min_raters': 1, 'required': False},
                {'kind': 'peer', 'name': 'Peers', 'weight': 100, 'min_raters': 3, 'required': True},
            ],
        }
        payload.update(overrides)
        return payload

    def test_cycle_below_floor_rejected_and_at_floor_accepted(self):
        self.assertEqual(self.admin_client.put(POLICY_URL, {
            'min_group_size': 5, 'org_report_min': 8, 'coverage_threshold': '0.750',
        }, format='json').status_code, 200)

        for field, value in (('min_group_size', 4), ('org_report_min', 7),
                             ('coverage_threshold', '0.600')):
            response = self.lead_client.post(
                EVAL + 'cycles/', self.make_cycle_payload(**{field: value}), format='json')
            self.assertEqual(response.status_code, 400, response.data)
            self.assertIn(field, response.data)
            self.assertIn('policy floor', str(response.data[field]))

        # At the floor: accepted.
        at_floor = self.lead_client.post(EVAL + 'cycles/', self.make_cycle_payload(
            min_group_size=5, org_report_min=8, coverage_threshold='0.750'), format='json')
        self.assertEqual(at_floor.status_code, 201, at_floor.data)
        # Stricter than the floor: accepted.
        stricter = self.lead_client.post(EVAL + 'cycles/', self.make_cycle_payload(
            name='Stricter', min_group_size=6, org_report_min=9, coverage_threshold='0.800',
            self_included_in_others=False), format='json')
        self.assertEqual(stricter.status_code, 201, stricter.data)

    def test_self_included_in_others_floor(self):
        response = self.lead_client.post(
            EVAL + 'cycles/', self.make_cycle_payload(self_included_in_others=True), format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('self_included_in_others', response.data)
        self.assertEqual(self.admin_client.put(
            POLICY_URL, {'self_included_in_others': True}, format='json').status_code, 200)
        allowed = self.lead_client.post(
            EVAL + 'cycles/', self.make_cycle_payload(self_included_in_others=True), format='json')
        self.assertEqual(allowed.status_code, 201, allowed.data)

    def test_existing_cycle_survives_policy_change_but_launch_rechecks_floor(self):
        cycle = self.lead_client.post(EVAL + 'cycles/', self.make_cycle_payload(), format='json').data
        # Raising the policy floor does not touch the stored cycle values.
        self.assertEqual(self.admin_client.put(
            POLICY_URL, {'min_group_size': 10}, format='json').status_code, 200)
        stored = EvaluationCycle.objects.get(pk=cycle['id'])
        self.assertEqual(stored.min_group_size, 3)
        # A cycle below the current floor cannot launch.
        blocked = self.lead_client.post(EVAL + f"cycles/{cycle['id']}/launch/", {}, format='json')
        self.assertEqual(blocked.status_code, 400, blocked.data)
        self.assertIn('min_group_size', blocked.data)
        # Lowering the floor back lets the same unchanged cycle launch.
        self.assertEqual(self.admin_client.put(
            POLICY_URL, {'min_group_size': 3}, format='json').status_code, 200)
        self.assertEqual(self.lead_client.post(
            EVAL + f"cycles/{cycle['id']}/launch/", {}, format='json').status_code, 200)
        # The stored values are still the cycle's own.
        stored.refresh_from_db()
        self.assertEqual((stored.min_group_size, stored.org_report_min), (3, 5))

    def test_scoring_applies_cycle_values_not_current_policy(self):
        cycle = self.lead_client.post(
            EVAL + 'cycles/', self.make_cycle_payload(min_group_size=3), format='json').data
        subject = self.add_subject(cycle['id']).data
        # Raise the policy floor after the cycle exists.
        self.assertEqual(self.admin_client.put(
            POLICY_URL, {'min_group_size': 9}, format='json').status_code, 200)
        stored = EvaluationCycle.objects.get(pk=cycle['id'])
        peer = stored.groups.get(kind='peer')
        behaviors = [b for c in stored.framework.competencies.all() for b in c.behaviors.all()]
        cycle_data = {
            'scale_min': stored.scale_min, 'scale_max': stored.scale_max,
            'coverage_threshold': str(stored.coverage_threshold),
            'min_group_size': stored.min_group_size,
            'self_included_in_others': stored.self_included_in_others,
            'identity_mode': 'confidential',
            'groups': [{'id': g.pk, 'kind': g.kind, 'min_raters': g.min_raters,
                        'weight': str(g.weight), 'required': g.required}
                       for g in stored.groups.all()],
            'competencies': [{'id': c.pk, 'code': c.code, 'weight': 1, 'behaviors': [
                {'id': b.pk, 'code': b.code, 'weight': 1, 'reverse': b.reverse}
                for b in c.behaviors.all()]}
                for c in stored.framework.competencies.all()],
            'subjects': [{'id': subject['id']}],
            'expected': {},
        }
        # Three raters in the protected peer group: enough for the cycle's own
        # min_group_size (3), suppressed if scoring used the raised policy (9).
        responses = [{'subject_id': subject['id'], 'group_id': peer.pk, 'rater_key': f'r{i}',
                       'answers': {str(b.pk): 4 for b in behaviors}} for i in range(3)]
        results = score_cycle(cycle_data, responses)
        peer_row = [g for g in list(results['subjects'].values())[0]['competencies'][0]['groups']
                    if g['kind'] == 'peer'][0]
        self.assertFalse(peer_row['suppressed'])
        self.assertEqual(results['meta']['min_group_size'], 3)
