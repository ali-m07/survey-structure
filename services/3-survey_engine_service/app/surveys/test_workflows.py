"""Operations workflow tests (X-10).

Security invariants asserted throughout: transitions are validated
server-side (invalid actions and out-of-turn votes are rejected); the
submitter can never approve their own case; in-flight cases keep their
frozen stage snapshot; the last concurrent deciding vote causes exactly
one transition and one decision notification; the public tracking page
leaks no case data, voters or attachments; exports are CSV-injection
guarded and marked no-store; attachment downloads are honestly refused
(503) until real storage exists.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .apis.workflows import TrackingThrottle
from .models import AuditEvent, Case, CaseEvent, CaseStage, CaseVote, Membership, WorkflowTemplate
from .test_authoring import AuthoringFixture

# These tests issue many anonymous tracking requests; DRF resolves the
# throttle rate once per process, so pin a high explicit rate on the class.
TrackingThrottle.rate = '10000/min'

BASE = '/api/v1/survey/workflows'


def stage(**overrides):
    base = {
        'id': 's1', 'mode': 'serial', 'roles': ['user:boss'],
        'allow_delegate': False, 'allow_return': False,
    }
    base.update(overrides)
    return base


class WorkflowFixture(AuthoringFixture):
    """A tenant with a submitter and named approvers for stage roles."""

    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_user('boss')
        self.boss_client = self.client_for(self.boss)
        self.chief = User.objects.create_user('chief')
        self.chief_client = self.client_for(self.chief)
        self.worker = User.objects.create_user('worker')
        self.worker_client = self.client_for(self.worker)
        for person, role in ((self.boss, 'viewer'), (self.chief, 'viewer'), (self.worker, 'viewer')):
            Membership.objects.create(user=person, tenant_id='a', role=role)
        self.templates = f'{BASE}/templates/'
        self.cases = f'{BASE}/cases/'

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def make_template(self, *stages_, name='Approvals'):
        return self.client.post(self.templates, {'name': name, 'stages': list(stages_)},
                                format='json')

    def make_case(self, template_id, data=None, attachments=None, title='Purchase request'):
        body = {'template': template_id, 'title': title, 'data': data or {'amount': 100}}
        if attachments is not None:
            body['attachments'] = attachments
        return self.client.post(self.cases, body, format='json')

    def submit_case(self, pk):
        return self.client.post(f'{self.cases}{pk}/submit/', {}, format='json')

    def vote(self, client, pk, body):
        return client.post(f'{self.cases}{pk}/vote/', body, format='json')

    def approved_case(self, *stages_, name='Approvals'):
        """Template + submitted case with a serial single-voter first stage."""
        template = self.make_template(*(stages_ or (stage(),)), name=name).data['id']
        created = self.make_case(template)
        self.submit_case(created.data['id'])
        return created.data['id']

    def approved_case_from(self, template_id):
        created = self.make_case(template_id)
        self.submit_case(created.data['id'])
        return created.data['id']


class TemplateTests(WorkflowFixture, TestCase):
    def test_stage_validation_rejects_bad_configs(self):
        # duplicate ids
        response = self.make_template(stage(), stage(), name='Dup')
        self.assertEqual(response.status_code, 400, response.data)
        # unknown mode
        response = self.make_template(stage(mode='weird'), name='Mode')
        self.assertEqual(response.status_code, 400)
        # empty roles
        response = self.make_template(stage(roles=[]), name='Roles')
        self.assertEqual(response.status_code, 400)
        # quorum without mode quorum
        response = self.make_template(stage(mode='serial', quorum=2), name='Q1')
        self.assertEqual(response.status_code, 400)
        # mode quorum without quorum
        response = self.make_template(stage(mode='quorum'), name='Q2')
        self.assertEqual(response.status_code, 400)
        # valid quorum passes
        response = self.make_template(stage(mode='quorum', quorum=2, roles=['user:boss', 'user:chief']),
                                      name='Q3')
        self.assertEqual(response.status_code, 201, response.data)
        # missing stages
        response = self.make_template(name='Empty')
        self.assertEqual(response.status_code, 400)

    def test_edit_blocked_with_in_flight_cases_and_snapshot_survives(self):
        # Case A in flight freezes the snapshot; the edit is blocked 409.
        template = self.make_template(stage(), name='Locked').data['id']
        case_id = self.approved_case_from(template)
        self.assertEqual(
            self.client.patch(f'{self.templates}{template}/', {'stages': [stage(id='other')]},
                              format='json').status_code,
            409)
        # Cancel releases the template; a later edit only affects new cases.
        self.client.post(f'{self.cases}{case_id}/cancel/', {}, format='json')
        self.assertEqual(
            self.client.patch(f'{self.templates}{template}/', {'stages': [stage(id='other')]},
                              format='json').status_code,
            200)
        # The cancelled case keeps its original snapshot...
        self.assertEqual(Case.objects.get(pk=case_id).stage_snapshot[0]['id'], 's1')
        # ...and a new case gets the new stages.
        fresh = self.make_case(template, data={'amount': 2})
        self.submit_case(fresh.data['id'])
        self.assertEqual(Case.objects.get(pk=fresh.data['id']).stage_snapshot[0]['id'], 'other')


class TransitionTests(WorkflowFixture, TestCase):
    def test_serial_first_vote_decides_and_advances(self):
        case_id = self.approved_case(stage(), stage(id='s2', roles=['user:chief']))
        vote = self.vote(self.boss_client, case_id, {'action': 'approve'})
        self.assertEqual(vote.status_code, 200, vote.data)
        self.assertEqual(vote.data['outcome'], 'advanced')
        case = Case.objects.get(pk=case_id)
        self.assertEqual(case.status, 'in_stage')
        self.assertEqual(case.current_stage_index, 1)
        self.assertEqual(case.stages.get(index=0).state, 'done')
        self.assertEqual(case.stages.get(index=1).state, 'active')
        # Second stage decides the case.
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'approve'}).data['outcome'],
                         'approved')
        case.refresh_from_db()
        self.assertEqual(case.status, 'approved')
        self.assertIsNotNone(case.closed_at)

    def test_parallel_requires_all_and_any_reject_decides(self):
        case_id = self.approved_case(stage(mode='parallel', roles=['user:boss', 'user:chief']))
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'approve'}).data['outcome'],
                         None)
        self.assertEqual(Case.objects.get(pk=case_id).status, 'in_stage')
        # A reject by the second voter decides immediately.
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'reject'}).data['outcome'],
                         'rejected')
        case = Case.objects.get(pk=case_id)
        self.assertEqual(case.status, 'rejected')
        self.assertEqual(case.stages.get(index=0).state, 'rejected')

    def test_any_one_approval_decides(self):
        case_id = self.approved_case(stage(mode='any', roles=['user:boss', 'user:chief']))
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'approve'}).data['outcome'],
                         'approved')

    def test_quorum_n_of_m(self):
        roles = ['user:boss', 'user:chief', 'user:worker']
        case_id = self.approved_case(stage(mode='quorum', quorum=2, roles=roles))
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'approve'}).data['outcome'],
                         None)
        second = self.vote(self.chief_client, case_id, {'action': 'approve'})
        self.assertEqual(second.data['outcome'], 'approved')
        # The third approver votes on the decided stage: 409.
        late = self.vote(self.worker_client, case_id, {'action': 'approve'})
        self.assertEqual(late.status_code, 409)
        self.assertEqual(late.data['code'], 'not_in_stage')

    def test_exactly_one_decision_event_for_concurrent_last_votes(self):
        roles = ['user:boss', 'user:chief']
        case_id = self.approved_case(stage(mode='parallel', roles=roles))
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'approve'}).data['outcome'],
                         None)
        # The deciding vote lands; a concurrent-simulated second approve on
        # the now-decided stage gets 409 and no extra decision event.
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'approve'}).data['outcome'],
                         'approved')
        late = self.vote(self.chief_client, case_id, {'action': 'approve'})
        self.assertEqual(late.status_code, 409)
        self.assertEqual(
            CaseEvent.objects.filter(case_id=case_id, kind='case.decided').count(), 1)
        self.assertEqual(Case.objects.get(pk=case_id).status, 'approved')

    def test_submitter_cannot_vote_on_own_case(self):
        case_id = self.approved_case(stage(roles=['edit_surveys']))
        # The creator holds edit_surveys via their editor membership; they
        # are still the submitter and must get 403.
        denied = self.vote(self.client, case_id, {'action': 'approve'})
        self.assertEqual(denied.status_code, 403)
        self.assertIn('own case', denied.data['detail'])
        self.assertFalse(CaseVote.objects.filter(case_id=case_id).exists())

    def test_only_active_stage_accepts_votes(self):
        case_id = self.approved_case(stage(), stage(id='s2', roles=['user:chief']))
        # chief is not an approver of stage 0.
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'approve'}).status_code, 403)

    def test_return_and_resubmit_resets_stages(self):
        case_id = self.approved_case(stage(mode='serial', roles=['user:boss'],
                                            allow_return=True))
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'return'}).data['outcome'],
                         'returned')
        case = Case.objects.get(pk=case_id)
        self.assertEqual(case.status, 'returned')
        # Resubmit by the creator resets every stage and restarts at 0.
        again = self.client.post(f'{self.cases}{case_id}/resubmit/', {}, format='json')
        self.assertEqual(again.status_code, 200, again.data)
        case.refresh_from_db()
        self.assertEqual(case.status, 'in_stage')
        self.assertEqual(case.current_stage_index, 0)
        self.assertEqual(case.stages.get(index=0).state, 'active')
        self.assertEqual(CaseVote.objects.filter(case_id=case_id).count(), 0)
        # The stage accepts a fresh vote and approves.
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'approve'}).data['outcome'],
                         'approved')

    def test_return_rejected_when_stage_disallows_it(self):
        case_id = self.approved_case(stage())  # allow_return defaults False
        denied = self.vote(self.boss_client, case_id, {'action': 'return'})
        self.assertEqual(denied.status_code, 400)

    def test_delegate_flow(self):
        case_id = self.approved_case(stage(mode='parallel', roles=['user:boss', 'user:chief'],
                                            allow_delegate=True))
        delegated = self.vote(self.boss_client, case_id,
                              {'action': 'delegate', 'delegate_to': 'worker'})
        self.assertEqual(delegated.status_code, 200, delegated.data)
        # The original voter's direct vote now 409s.
        direct = self.vote(self.boss_client, case_id, {'action': 'approve'})
        self.assertEqual(direct.status_code, 409)
        self.assertEqual(direct.data['code'], 'already_delegated')
        # The delegate's approval satisfies the delegator's slot.
        self.assertEqual(self.vote(self.worker_client, case_id, {'action': 'approve'}).data['outcome'],
                         None)
        self.assertEqual(self.vote(self.chief_client, case_id, {'action': 'approve'}).data['outcome'],
                         'approved')
        self.assertTrue(CaseEvent.objects.filter(case_id=case_id, kind='case.delegated').exists())

    def test_delegate_blocked_when_disallowed(self):
        case_id = self.approved_case(stage())  # allow_delegate defaults False
        denied = self.vote(self.boss_client, case_id,
                           {'action': 'delegate', 'delegate_to': 'worker'})
        self.assertEqual(denied.status_code, 400)

    def test_invalid_action_rejected(self):
        case_id = self.approved_case(stage())
        self.assertEqual(self.vote(self.boss_client, case_id, {'action': 'abstain'}).status_code, 400)
        self.assertEqual(self.vote(self.boss_client, case_id, {}).status_code, 400)


class CaseLifecycleTests(WorkflowFixture, TestCase):
    def test_create_validates_and_snapshots_on_submit(self):
        template = self.make_template(stage()).data['id']
        empty = self.client.post(self.cases, {'template': template, 'title': 'x', 'data': {}},
                                 format='json')
        self.assertEqual(empty.status_code, 201)  # drafts may be empty
        # Submitting empty form data is rejected.
        case_id = empty.data['id']
        self.assertEqual(self.submit_case(case_id).status_code, 400)
        # Bad attachments are rejected.
        bad = self.make_case(template, attachments=[{'name': 'x' * 201, 'size': 1, 'content_hash': 'h'}])
        self.assertEqual(bad.status_code, 400)
        bad = self.make_case(template, attachments=[{'name': 'x', 'size': 11 * 1024 * 1024,
                                                     'content_hash': 'h'}])
        self.assertEqual(bad.status_code, 400)
        # Good attachments store metadata with the honest pending flag.
        good = self.make_case(template, attachments=[{'name': 'receipt.pdf', 'size': 1024,
                                                      'content_hash': 'abc'}])
        self.assertEqual(good.status_code, 201, good.data)
        entry = good.data['attachments'][0] if 'attachments' in good.data else None
        stored = Case.objects.get(pk=good.data['id']).attachments
        self.assertEqual(stored[0]['storage'], 'pending_real_storage')
        # Submit snapshots the stages and materializes stage 0 active.
        self.assertEqual(self.submit_case(good.data['id']).status_code, 200)
        case = Case.objects.get(pk=good.data['id'])
        self.assertEqual(case.stage_snapshot[0]['id'], 's1')
        self.assertEqual(case.stages.get(index=0).state, 'active')
        self.assertEqual(case.status, 'in_stage')
        self.assertTrue(CaseEvent.objects.filter(case=case, kind='case.submitted').exists())

    def test_attachment_download_refused_with_503(self):
        template = self.make_template(stage()).data['id']
        case_id = self.make_case(template).data['id']
        response = self.client.get(f'{self.cases}{case_id}/attachments/')
        self.assertEqual(response.status_code, 503)
        self.assertIn('attachment storage not configured', response.data['detail'])

    def test_cancel_before_decided_only(self):
        template = self.make_template(stage()).data['id']
        case_id = self.approved_case_from(template)
        cancelled = self.client.post(f'{self.cases}{case_id}/cancel/', {}, format='json')
        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.assertEqual(Case.objects.get(pk=case_id).status, 'cancelled')
        again = self.client.post(f'{self.cases}{case_id}/cancel/', {}, format='json')
        self.assertEqual(again.status_code, 409)
        # Decided cases cannot be cancelled either.
        other = self.approved_case_from(template)
        self.vote(self.boss_client, other, {'action': 'approve'})
        self.assertEqual(self.client.post(f'{self.cases}{other}/cancel/', {},
                                          format='json').status_code, 409)

    def test_escalate_lists_overdue_stages_and_records_events(self):
        template = self.make_template(stage(sla_hours=1), name='SLA').data['id']
        case_id = self.approved_case_from(template)
        # Not overdue yet.
        fresh = self.boss_client.post(f'{self.cases}{case_id}/escalate/', {}, format='json')
        self.assertEqual(fresh.status_code, 403)  # boss is a viewer, not admin
        # The template creator (editor) is also not an admin...
        admin = User.objects.create_user('admin')
        Membership.objects.create(user=admin, tenant_id='a', role='admin')
        admin_client = self.client_for(admin)
        none_due = admin_client.post(f'{self.cases}{case_id}/escalate/', {}, format='json')
        self.assertEqual(none_due.status_code, 200, none_due.data)
        self.assertEqual(none_due.data['overdue'], [])
        # Push the stage entry past its SLA window.
        CaseStage.objects.filter(case_id=case_id).update(
            entered_at=timezone.now() - timedelta(hours=2))
        overdue = admin_client.post(f'{self.cases}{case_id}/escalate/', {}, format='json')
        self.assertEqual(len(overdue.data['overdue']), 1)
        self.assertTrue(CaseEvent.objects.filter(case_id=case_id, kind='case.escalated').exists())


class VisibilityTests(WorkflowFixture, TestCase):
    def test_outsider_and_uninvolved_viewer_get_404(self):
        template = self.make_template(stage()).data['id']
        case_id = self.approved_case_from(template)
        # A member of another tenant.
        outsider = User.objects.create_user('outsider')
        Membership.objects.create(user=outsider, tenant_id='b', role='admin')
        outsider_client = self.client_for(outsider)
        self.assertEqual(outsider_client.get(f'{self.cases}{case_id}/').status_code, 404)
        # An uninvolved same-tenant member.
        self.assertEqual(self.worker_client.get(f'{self.cases}{case_id}/').status_code, 404)
        # Not in the case list either.
        listed = self.worker_client.get(self.cases).data['results']
        self.assertEqual(listed, [])
        # The creator and the active-stage approver see it.
        self.assertEqual(self.client.get(f'{self.cases}{case_id}/').status_code, 200)
        self.assertEqual(self.boss_client.get(f'{self.cases}{case_id}/').status_code, 200)
        # The creator appears in their own list.
        self.assertEqual(len(self.client.get(self.cases).data['results']), 1)

    def test_view_responses_on_linked_survey_grants_read(self):
        template = self.make_template(stage(roles=['user:boss']), name='Linked').data['id']
        created = self.make_case(template, data={'amount': 1})
        case_id = created.data['id']
        # Link the case's survey... cases link at creation; use the fixture survey.
        response = self.client.post(self.cases, {
            'template': template, 'survey': self.survey.pk,
            'title': 'Linked case', 'data': {'amount': 1},
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        linked_id = response.data['id']
        self.submit_case(linked_id)
        # Tenant-level defaults cannot grant access to someone else's private survey.
        from .models import Space, SpaceMembership
        url = f'{self.cases}{linked_id}/'
        for client in (self.boss_client, self.worker_client):
            self.assertEqual(client.get(url).status_code, 404)
            self.assertNotIn(linked_id, [row['id'] for row in client.get(self.cases).data['results']])
        space = Space.objects.create(name='Purchasing', tenant_id='a')
        self.survey.space = space
        self.survey.save(update_fields=['space'])
        grant = SpaceMembership.objects.create(space=space, role='viewer',
            membership=Membership.objects.get(user=self.worker, tenant_id='a'))
        self.assertEqual(self.worker_client.get(url).status_code, 200)
        grant.delete()
        self.assertEqual(self.worker_client.get(url).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 404)
        body = {'template': template, 'title': 'Restricted', 'data': {'amount': 1}}
        for value in (self.survey.pk, True, {}, -1):
            response = self.client.post(self.cases, dict(body, survey=value), format='json')
            self.assertEqual(response.status_code, 400)


class TrackingAndExportTests(WorkflowFixture, TestCase):
    def test_tracking_page_shows_no_sensitive_data(self):
        template = self.make_template(stage()).data['id']
        case_id = self.approved_case_from(template)
        code = Case.objects.get(pk=case_id).tracking_code
        anon = APIClient()
        response = anon.get(f'{BASE}/track/{code}/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['tracking_code'], code)
        self.assertEqual(response.data['status'], 'in_stage')
        self.assertEqual(response.data['current_stage'], 's1')
        # No data, voters, attachments or ids anywhere in the payload.
        content = response.content.decode()
        for secret in ('amount', 'boss', 'chief', 'receipt', 'data', 'votes', 'attachments',
                       'created_by'):
            self.assertNotIn(secret, content)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        # Unknown codes 404 without revealing anything.
        self.assertEqual(anon.get(f'{BASE}/track/WF-deadbeefba/').status_code, 404)

    def test_tracking_codes_are_unique_and_nonguessable(self):
        template = self.make_template(stage()).data['id']
        codes = {self.make_case(template, title=f'c{i}').data['tracking_code'] for i in range(5)}
        self.assertEqual(len(codes), 5)
        for code in codes:
            self.assertTrue(code.startswith('WF-'))
            self.assertEqual(len(code), 13)

    def test_export_json_and_csv_guarded(self):
        template = self.make_template(stage(allow_return=True)).data['id']
        case_id = self.approved_case_from(template)
        # A note that would be a formula in a spreadsheet.
        self.vote(self.boss_client, case_id, {'action': 'approve', 'note': '=cmd|/c calc'})
        exported = self.client.get(f'{self.cases}{case_id}/export/?format=csv')
        self.assertEqual(exported.status_code, 200, exported.content)
        self.assertEqual(exported['Cache-Control'], 'private, no-store')
        self.assertEqual(exported['Content-Type'], 'text/csv; charset=utf-8')
        body = exported.content.decode()
        # No cell may start the formula text; the guard prefixed it.
        self.assertNotIn(',=cmd', body)
        self.assertIn("'=cmd", body)
        json_export = self.client.get(f'{self.cases}{case_id}/export/?format=json')
        self.assertEqual(json_export.status_code, 200)
        self.assertEqual(json_export['Cache-Control'], 'private, no-store')
        self.assertIn('votes', json_export.data)
        # The export is audited.
        self.assertTrue(AuditEvent.objects.filter(action='export.case',
                                                 object_id=str(case_id)).exists())

    def test_export_permission_required(self):
        template = self.make_template(stage(), name='Locked export').data['id']
        case_id = self.approved_case_from(template)
        # boss (viewer, export in defaults) can export via involvement.
        self.assertEqual(self.boss_client.get(f'{self.cases}{case_id}/export/').status_code, 200)
        # Template-only case: uninvolved viewer without involvement is 404.
        outsider = User.objects.create_user('stranger')
        Membership.objects.create(user=outsider, tenant_id='a', role='viewer')
        self.assertEqual(self.client_for(outsider).get(f'{self.cases}{case_id}/export/').status_code, 404)
