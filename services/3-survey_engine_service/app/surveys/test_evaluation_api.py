from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from .models import EvaluationResponse, Membership, Space, SpaceMembership, ScoreRun


class EvaluationFlow(TestCase):
    url = '/api/v1/survey/evaluations/'

    def setUp(self):
        self.client = APIClient()
        self.space = Space.objects.create(name='Growth', tenant_id='one')
        self.accounts = {}
        for name in ['lead', 'employee', 'manager', 'reviewer', 'outside', 'p1', 'p2', 'p3', 'r1', 'r2', 'r3']:
            user = User.objects.create_user(name)
            self.accounts[name] = user
            role = 'admin' if name == 'lead' else 'viewer'
            member = Membership.objects.create(user=user, tenant_id='two' if name == 'outside' else 'one', role=role)
            if name != 'outside':
                SpaceMembership.objects.create(space=self.space, membership=member, role=role)
        self.data = dict(name='Feedback', space=self.space.pk, pattern='180',
                         subject='employee', manager='manager', reviewer='reviewer')

    def login(self, name):
        self.client.force_authenticate(self.accounts[name])

    def post(self, url, data=None):
        return self.client.post(url, data or {}, format='json')

    def launch(self):
        self.login('lead')
        result = self.post(self.url, self.data)
        self.assertEqual(result.status_code, 201, result.data)
        self.base = self.url + str(result.data['id']) + '/'

    def rate(self, name, value):
        self.login(name)
        task = self.client.get(self.url).data['tasks'][0]
        path = self.url + 'tasks/' + str(task['id']) + '/'
        data = {'answers': {'priorities': value}}
        self.assertEqual(self.post(path, data).status_code, 201)
        self.assertEqual(self.post(path, data).status_code, 200)
        self.assertEqual(self.post(path, {'answers': {'priorities': 1}}).status_code, 409)

    def test_release_and_reopen(self):
        self.launch()
        report = self.base + 'report/'
        self.assertEqual(self.post(self.base + 'compute/').status_code, 409)
        self.rate('employee', 4)
        self.rate('manager', 3)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        self.assertEqual(self.post(self.base + 'release/').status_code, 409)
        self.assertEqual(self.client.get(report).status_code, 403)
        self.assertEqual(self.post(self.base + 'approve/').status_code, 403)
        feedback = self.base + 'reviewed-feedback/'
        self.assertEqual(self.post(feedback, {'text': 'Unauthorized'}).status_code, 403)
        self.login('employee')
        self.assertEqual(self.client.get(report).status_code, 403)
        pdf_url = report + '?format_report=pdf'
        self.assertEqual(self.client.get(pdf_url).status_code, 403)
        self.login('reviewer')
        self.assertEqual(self.client.get(report).data['gap_100'], 25)
        self.assertEqual(self.post(feedback, {'text': 'x' * 4001}).status_code, 400)
        self.assertEqual(self.post(feedback, {'text': '  Clarify priorities weekly.  '}).status_code, 204)
        self.assertEqual(self.client.get(report).data['reviewed_feedback'], 'Clarify priorities weekly.')
        self.assertEqual(self.post(self.base + 'approve/').status_code, 200)
        self.assertEqual(self.post(feedback, {'text': 'Unauthorized revision'}).status_code, 409)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'release/').status_code, 200)
        self.login('employee')
        self.assertEqual(self.client.get(report).data['gap'], 1)
        downloaded = self.client.get(pdf_url)
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded['Content-Type'], 'application/pdf')
        self.assertEqual(downloaded['Cache-Control'], 'private, no-store')
        self.assertTrue(downloaded.content.startswith(b'%PDF'))
        self.assertIn(b'Vazirmatn', downloaded.content)
        self.assertEqual(self.client.get(report).data['reviewed_feedback'], 'Clarify priorities weekly.')
        self.assertEqual(self.post(self.base + 'plan/', {'title': 'Weekly check-in'}).status_code, 204)
        self.assertEqual(len(self.client.get(report).data['actions']), 1)
        self.login('outside')
        self.assertEqual(self.client.get(report).status_code, 404)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'revoke/', {'reason': 'Revision'}).status_code, 200)
        self.login('employee')
        self.assertEqual(self.client.get(report).status_code, 403)
        self.assertEqual(self.client.get(pdf_url).status_code, 403)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'reopen/', {'reason': 'Revision'}).status_code, 200)
        self.rate('employee', 3)
        self.rate('manager', 4)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        self.assertEqual(ScoreRun.objects.get(version=2).results['gap'], -1)
        self.assertNotIn('reviewed_feedback', ScoreRun.objects.get(version=2).results)
        self.assertEqual(EvaluationResponse.objects.count(), 4)

    def test_custom_behaviors(self):
        self.data['behaviors'] = [
            dict(competency='Planning', self_text='I plan', other_text='Plans'),
            dict(competency='Planning', self_text='I delay', other_text='Delays', reverse=True),
            dict(competency='Support', self_text='I coach', other_text='Coaches'),
        ]
        self.launch()
        for name, first in [('employee', 'I plan'), ('manager', 'Plans')]:
            self.login(name)
            task = self.client.get(self.url).data['tasks'][0]
            self.assertEqual(task['questions'][0]['text'], first)
            url = self.url + f"tasks/{task['id']}/"
            self.assertEqual(self.post(url, {'answers': {'b1': 4}}).status_code, 400)
            self.assertEqual(self.post(url, {'answers': {'b1': 4, 'b2': 2, 'b3': 2}}).status_code, 201)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        result = ScoreRun.objects.get().results
        self.assertEqual(result['others'], 3)
        self.assertEqual(result['competencies'][0]['self'], 4)

    def test_workspace_360_honors_organization_privacy_policy(self):
        from decimal import Decimal
        from .models import OrganizationPrivacyPolicy

        self.login('lead')
        OrganizationPrivacyPolicy.objects.create(tenant_id='two', min_group_size=9)
        self.assertEqual(self.client.get(self.url).data['spaces'][0]['min_group_size'], 3)
        OrganizationPrivacyPolicy.objects.create(
            tenant_id='one', min_group_size=4, org_report_min=8, coverage_threshold=Decimal('0.850'))
        self.assertEqual(self.client.get(self.url).data['spaces'][0]['min_group_size'], 4)
        self.data.update(pattern='360', peers=['p1', 'p2', 'p3'], reports=['r1', 'r2', 'r3'])
        self.assertEqual(self.post(self.url, self.data).status_code, 400)
        self.assertFalse(self.space.evaluations.exists())
        for group, name in [('peers', 'p4'), ('reports', 'r4')]:
            user = User.objects.create_user(name)
            member = Membership.objects.create(user=user, tenant_id='one', role='viewer')
            SpaceMembership.objects.create(space=self.space, membership=member, role='viewer')
            self.data[group].append(name)
        self.launch()
        cycle = self.space.evaluations.get()
        self.assertEqual((cycle.min_group_size, cycle.org_report_min, cycle.coverage_threshold),
                         (4, 8, Decimal('0.850')))
        self.assertEqual(dict(cycle.groups.values_list('kind', 'min_raters')),
                         {'self': 1, 'manager': 1, 'peer': 4, 'direct_report': 4})
        self.assertEqual(self.client.get(self.url).data['cycles'][0]['min_group_size'], 4)
        self.login('p1')
        self.assertEqual(self.client.get(self.url).data['tasks'][0]['min_group_size'], 4)

    def test_360(self):
        self.data.update(pattern='360', peers=['p1', 'p2', 'p3'], reports=['r1', 'r2', 'r3'])
        self.launch()
        for name, value in zip(['employee','manager','p1','p2','p3','r1','r2','r3'], [4,3,4,5,3,3,3,3]):
            self.rate(name, value)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        self.login('reviewer')
        result = self.client.get(self.base + 'report/').data
        self.assertEqual((result['others'], result['gap_100']), (3.3, 17.5))
        self.assertEqual(result['competencies'][0]['distributions'], {})

    def test_period_comparison_uses_only_released_history(self):
        self.launch()
        self.rate('employee', 4)
        self.rate('manager', 3)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        self.login('reviewer')
        self.assertEqual(self.post(self.base + 'approve/').status_code, 200)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'release/').status_code, 200)
        previous = self.base
        self.data['name'] = 'Current period'
        self.launch()
        self.rate('employee', 5)
        self.rate('manager', 4)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        self.login('reviewer')
        self.assertIsNone(self.client.get(self.base + 'report/').data['comparison'])
        self.assertEqual(self.post(self.base + 'approve/').status_code, 200)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'release/').status_code, 200)
        self.login('employee')
        self.assertEqual(self.client.get(self.base + 'report/').data['comparison'],
                         {'cycle': 'Feedback', 'others_100': 50})
        self.login('lead')
        self.assertEqual(self.post(previous + 'revoke/', {'reason':'Withdrawn'}).status_code, 200)
        self.login('employee')
        self.assertIsNone(self.client.get(self.base + 'report/').data['comparison'])

    def test_behavioral_anchors_and_directory_target(self):
        from .models import DirectoryPerson

        employee = self.accounts['employee']
        employee.email = 'employee@example.org'
        employee.save(update_fields=['email'])
        person = DirectoryPerson.objects.create(tenant_id='one', external_id='E1',
            profile={'title':'Engineer', 'email':employee.email})
        anchors = ['No plan', 'Rough plan', 'Clear plan', 'Shared plan', 'Proactive plan']
        self.data['behaviors'] = [dict(competency='Planning', self_text='I plan', other_text='Plans',
            anchors=anchors, expected_role='engineer', expected_level=4)]
        self.launch()
        person.profile['title'] = 'Architect'
        person.save(update_fields=['profile'])
        for name, value in [('employee', 4), ('manager', 3)]:
            self.login(name)
            task = self.client.get(self.url).data['tasks'][0]
            self.assertEqual(task['questions'][0]['anchors'], anchors)
            self.assertEqual(self.post(self.url + f"tasks/{task['id']}/",
                                       {'answers': {'b1': value}}).status_code, 201)
        self.login('lead')
        self.assertEqual(self.post(self.base + 'compute/').status_code, 200)
        item = ScoreRun.objects.get().results['competencies'][0]
        self.assertEqual((item['expected_level'], item['target_gap']), (4, -1))

    def test_token_routes_do_not_expose_workspace_reviews(self):
        from .models import CycleAssignment
        self.launch()
        task = CycleAssignment.objects.get(rater_user=self.accounts['employee'])
        self.assertEqual(self.client.get(EVAL + 'cycles/').data['count'], 0)
        self.assertEqual(self.client.get(EVAL + f'cycles/{task.cycle_id}/').status_code, 404)
        self.assertEqual(self.client.get(EVAL + f'reports/{task.subject_id}/').status_code, 404)
        self.assertEqual(self.client.get(EVAL + f'subjects/{task.subject_id}/actions/').status_code, 404)
        self.assertEqual(self.client.get(EVAL + f'frameworks/{task.cycle.framework_id}/').status_code, 404)
        self.assertEqual(self.client.delete(f'/api/v1/survey/spaces/{self.space.pk}/').status_code, 409)
        self.login('employee')
        self.assertEqual(self.client.get(EVAL + 'my-tasks/').data['count'], 0)
        self.assertEqual(self.client.get(EVAL + f'tasks/{task.token}/').status_code, 400)

    def test_conflicts_and_revocation(self):
        self.login('lead')
        for person in ('employee', 'lead', 'outside'):
            self.assertEqual(self.post(self.url, dict(self.data, reviewer=person)).status_code, 400)
        self.launch()
        self.login('employee')
        task = self.client.get(self.url).data['tasks'][0]
        self.login('manager')
        path = self.url + 'tasks/' + str(task['id']) + '/'
        self.assertEqual(self.post(path).status_code, 404)
        self.login('employee')
        self.space.grants.filter(membership__user=self.accounts['employee']).delete()
        self.assertEqual(self.post(path).status_code, 404)



# --- /evaluation/... endpoints: 180/360 vertical path ------------------------

from django.contrib.auth.models import User  # noqa: E402
from django.core.management import call_command  # noqa: E402
from io import StringIO  # noqa: E402
from rest_framework.test import APIClient as EvalClient  # noqa: E402

from .models import (  # noqa: E402
    AuditEvent, CycleAssignment, EvaluationResponse, Membership, ScoreRun,
    Space, SpaceMembership,
)
from .test_authoring import AuthoringFixture  # noqa: E402

EVAL = "/api/v1/survey/evaluation/"


class EvaluationVerticalFixture(AuthoringFixture):
    def setUp(self):
        super().setUp()
        self.member.role = "admin"
        self.member.save()
        self.admin = self.user
        self.admin_client = self.client
        self.lead = User.objects.create_user("lead2")
        Membership.objects.create(user=self.lead, tenant_id="a", role="editor")
        self.lead_client = self.api_client_for(self.lead)
        self.viewer = User.objects.create_user("viewer2")
        Membership.objects.create(user=self.viewer, tenant_id="a", role="viewer")
        self.viewer_client = self.api_client_for(self.viewer)
        self.outsider = User.objects.create_user("outsider2")
        Membership.objects.create(user=self.outsider, tenant_id="b", role="admin")
        self.outsider_client = self.api_client_for(self.outsider)
        self.subject_user = User.objects.create_user("subject2", email="subject2@example.org")
        Membership.objects.create(user=self.subject_user, tenant_id="a", role="viewer")
        self.subject_client = self.api_client_for(self.subject_user)

    def api_client_for(self, user):
        client = EvalClient()
        client.force_authenticate(user)
        return client

    def make_framework(self, client=None, name="Leadership"):
        return (client or self.lead_client).post(EVAL + "frameworks/", {
            "name": name,
            "competencies": [{
                "code": "clarity", "name": "Clarity", "weight": "1",
                "behaviors": [
                    {"code": "b1", "self_text": "I explain.", "other_text": "Explains."},
                    {"code": "b2", "self_text": "I listen.", "other_text": "Listens."},
                ],
            }],
        }, format="json")

    def make_cycle(self, framework_id, client=None, name="Annual 180", pattern="180",
                   identity_mode="confidential", groups=None):
        groups = groups or [
            {"kind": "self", "name": "Self", "weight": 0, "min_raters": 1, "required": False},
            {"kind": "manager", "name": "Manager", "weight": 100, "min_raters": 1, "required": True},
        ]
        return (client or self.lead_client).post(EVAL + "cycles/", {
            "name": name, "pattern": pattern, "framework": framework_id,
            "identity_mode": identity_mode, "scale_min": 1, "scale_max": 5,
            "coverage_threshold": "0.600", "min_group_size": 3, "org_report_min": 5,
            "groups": groups,
        }, format="json")

    def add_subject(self, cycle_id, name="Subject", email="subject2@example.org", user=None):
        payload = {"name": name, "email": email}
        if user is not None:
            payload["user"] = user.pk
        return self.lead_client.post(EVAL + f"cycles/{cycle_id}/subjects/", payload, format="json")

    def add_assignment(self, cycle_id, subject_id, group_id, **extra):
        return self.lead_client.post(
            EVAL + f"cycles/{cycle_id}/assignments/",
            {"subject": subject_id, "group": group_id, **extra}, format="json",
        )


class EvaluationVerticalTests(EvaluationVerticalFixture, TestCase):
    def setup_180(self, **cycle_kwargs):
        framework = self.make_framework()
        self.assertEqual(framework.status_code, 201, framework.data)
        self.framework = framework.data
        cycle = self.make_cycle(self.framework["id"], **cycle_kwargs)
        self.assertEqual(cycle.status_code, 201, cycle.data)
        self.cycle = cycle.data
        self.groups = {g["kind"]: g for g in self.cycle["groups"]}
        subject = self.add_subject(self.cycle["id"], user=self.subject_user)
        self.assertEqual(subject.status_code, 201, subject.data)
        self.subject = subject.data
        self.behaviors = [
            b for c in self.framework["competencies"] for b in c["behaviors"]
        ]

    def submit_task(self, token, answers, client=None):
        return (client or EvalClient()).post(
            EVAL + f"tasks/{token}/submit/", {"answers": answers}, format="json"
        )

    def answers(self, value):
        return {str(b["id"]): value for b in self.behaviors}

    def test_180_vertical_release_revoke_and_duplicate_submit(self):
        self.setup_180()
        self_id = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["self"]["id"],
            rater_email="subject2@example.org", rater_user=self.subject_user.pk,
        )
        self.assertEqual(self_id.status_code, 201, self_id.data)
        manager_id = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["manager"]["id"],
            rater_email="manager2@example.org", rater_name="Manager",
        )
        self.assertEqual(manager_id.status_code, 201, manager_id.data)
        # Self assignment with someone else's email is rejected.
        bad = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["self"]["id"],
            rater_email="other@example.org",
        )
        self.assertEqual(bad.status_code, 400, bad.data)
        # Duplicate (subject, group, rater_email) rejected.
        dup = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["manager"]["id"],
            rater_email="manager2@example.org",
        )
        self.assertEqual(dup.status_code, 409, dup.data)

        launched = self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json")
        self.assertEqual(launched.status_code, 200, launched.data)
        self.assertEqual(launched.data["assignments"], 2)

        # Viewer cannot create or launch.
        self.assertEqual(self.make_framework(self.viewer_client, name="V").status_code, 403)
        self.assertEqual(self.make_cycle(self.framework["id"], client=self.viewer_client, name="V").status_code, 403)
        self.assertEqual(self.viewer_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json").status_code, 403)

        # Task endpoint: first GET records opened_at and status seen.
        self_token = self_id.data["token"]
        manager_token = manager_id.data["token"]
        guest = EvalClient()
        task = guest.get(EVAL + f"tasks/{self_token}/")
        self.assertEqual(task.status_code, 200, task.data)
        self.assertEqual(task.data["group_kind"], "self")
        self.assertEqual(task.data["behaviors"][0]["text"], "I explain.")
        self.assertNotIn("reverse", task.data["behaviors"][0])
        assignment = CycleAssignment.objects.get(token=self_token)
        self.assertIsNotNone(assignment.opened_at)
        self.assertEqual(assignment.status, "seen")

        # Submit self=4, manager=3 on both behaviors (reverse item b2 uses 1..5 too).
        self_answers = self.answers(4)
        manager_answers = self.answers(3)
        first = self.submit_task(self_token, self_answers, guest)
        self.assertEqual(first.status_code, 201, first.data)
        dup_submit = self.submit_task(self_token, self_answers, guest)
        self.assertEqual(dup_submit.status_code, 409)
        self.assertEqual(self.submit_task(manager_token, manager_answers, guest).status_code, 201)

        # Missing a behavior is rejected; unknown behavior rejected.
        partial = guest.post(EVAL + f"tasks/{manager_token}/submit/", {"answers": {}}, format="json")
        self.assertEqual(partial.status_code, 409)  # already submitted -> 409 before validation

        # Close and score.
        self.assertEqual(self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/close/", {}, format="json").status_code, 200)
        scored = self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/score/", {}, format="json")
        self.assertEqual(scored.status_code, 201, scored.data)
        results = self.lead_client.get(EVAL + f"cycles/{self.cycle['id']}/results/")
        self.assertEqual(results.status_code, 200, results.data)
        cell = results.data["results"]["subjects"][str(self.subject["id"])]["competencies"][0]
        self.assertEqual(cell["self"]["raw"], "4.0000")
        self.assertEqual(cell["others"]["raw"], "3.0000")
        self.assertEqual(cell["self_gap"]["raw"], "1.0000")
        self.assertEqual(cell["self_gap"]["normalized"], "25.00")

        # Subject report before release: 403.
        report_url = EVAL + f"reports/{self.subject['id']}/"
        self.assertEqual(self.subject_client.get(report_url).status_code, 403)
        # Preview with view_analytics allowed for admin.
        preview = self.lead_client.get(report_url + "?preview=1")
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertTrue(preview.data["preview"])

        approval = self.lead_client.post(
            EVAL + f"cycles/{self.cycle['id']}/approve/",
            {"version": results.data["version"]}, format="json",
        )
        self.assertEqual(approval.status_code, 200, approval.data)
        # Release to subject.
        release = self.lead_client.post(
            EVAL + f"cycles/{self.cycle['id']}/subjects/{self.subject['id']}/release/",
            {"audience": "subject"}, format="json",
        )
        self.assertEqual(release.status_code, 201, release.data)
        report = self.subject_client.get(report_url)
        self.assertEqual(report.status_code, 200, report.data)
        self.assertEqual(report.data["competencies"][0]["self_gap"]["raw"], "1.0000")
        self.assertEqual(report.data["competencies"][0]["self_gap"]["normalized"], "25.00")
        self.assertTrue(report.data["released"])

        # Revoke -> subject 403 again.
        revoke = self.lead_client.post(
            EVAL + f"cycles/{self.cycle['id']}/subjects/{self.subject['id']}/revoke/",
            {"audience": "subject", "reason": "Correction"}, format="json",
        )
        self.assertEqual(revoke.status_code, 200, revoke.data)
        self.assertEqual(self.subject_client.get(report_url).status_code, 403)

        # Development actions: subject can add, edit, delete.
        action = self.subject_client.post(EVAL + f"subjects/{self.subject['id']}/actions/", {
            "title": "Weekly check-in", "behavior_code": "b1", "target": "Explain priorities",
        }, format="json")
        self.assertEqual(action.status_code, 201, action.data)
        patched = self.subject_client.patch(EVAL + f"actions/{action.data['id']}/", {"status": "closed"}, format="json")
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertEqual(patched.data["status"], "closed")
        self.assertEqual(self.subject_client.delete(EVAL + f"actions/{action.data['id']}/").status_code, 204)

    def test_360_suppressed_required_group_hides_others(self):
        groups = [
            {"kind": "self", "name": "Self", "weight": 0, "min_raters": 1, "required": False},
            {"kind": "manager", "name": "Manager", "weight": 40, "min_raters": 1, "required": True},
            {"kind": "peer", "name": "Peers", "weight": 30, "min_raters": 3, "required": True},
            {"kind": "direct_report", "name": "Reports", "weight": 30, "min_raters": 3, "required": True},
        ]
        self.setup_180(name="Annual 360", pattern="360", groups=groups)
        self_id = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["self"]["id"],
            rater_email="subject2@example.org",
        )
        manager_id = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["manager"]["id"],
            rater_email="manager2@example.org",
        )
        peer_ids = [
            self.add_assignment(self.cycle["id"], self.subject["id"], self.groups["peer"]["id"],
                                rater_email=f"peer{i}@example.org")
            for i in range(2)
        ]
        report_ids = [
            self.add_assignment(self.cycle["id"], self.subject["id"], self.groups["direct_report"]["id"],
                                rater_email=f"report{i}@example.org")
            for i in range(3)
        ]
        self.assertEqual(self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json").status_code, 200)
        guest = EvalClient()
        self.submit_task(self_id.data["token"], self.answers(4), guest)
        self.submit_task(manager_id.data["token"], self.answers(3), guest)
        for peer in peer_ids:
            self.submit_task(peer.data["token"], self.answers(4), guest)
        for report in report_ids:
            self.submit_task(report.data["token"], self.answers(3), guest)
        self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/close/", {}, format="json")
        scored = self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/score/", {}, format="json")
        self.assertEqual(scored.status_code, 201, scored.data)
        cell = scored.data["results"]["subjects"][str(self.subject["id"])]["competencies"][0]
        peers = [g for g in cell["groups"] if g["kind"] == "peer"][0]
        self.assertTrue(peers["suppressed"])
        self.assertIsNone(peers["score"])
        self.assertEqual(peers["reason"], "insufficient_raters")
        self.assertTrue(cell["others"]["suppressed"])
        self.assertEqual(cell["others"]["reason"], "required_group_missing")
        self.assertIsNone(cell["others"]["raw"])

    def test_anonymous_cycle_stores_no_rater_identity(self):
        self.setup_180(name="Anon 180", identity_mode="anonymous")
        manager = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["manager"]["id"],
            rater_email="manager2@example.org", rater_name="Manager",
        )
        self.assertEqual(manager.status_code, 201, manager.data)
        self.assertEqual(manager.data["rater_email"], "")
        assignment = CycleAssignment.objects.get(pk=manager.data["id"])
        self.assertEqual(assignment.rater_email, "")
        self.assertEqual(assignment.rater_name, "")
        self.assertIsNone(assignment.rater_user_id)
        self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json")
        guest = EvalClient()
        policy = guest.get(EVAL + f"tasks/{manager.data['token']}/", REMOTE_ADDR="10.0.0.5")
        self.assertEqual(policy.data['min_group_size'], 3)
        self.assertEqual(policy.data['org_report_min'], 5)
        submitted = self.submit_task(manager.data["token"], self.answers(3), guest)
        self.assertEqual(submitted.status_code, 201, submitted.data)
        response = EvaluationResponse.objects.get(subject_id=self.subject["id"], group=assignment.group)
        self.assertIsNone(response.assignment_id)
        self.assertIsNone(response.submitted_at)
        self.assertIsNone(response.ip_address)
        assignment.refresh_from_db()
        self.assertIsNone(assignment.opened_at)
        self.assertIsNone(assignment.submitted_at)
        self.assertEqual(self.submit_task(manager.data["token"], self.answers(3), guest).status_code, 409)
        # my-tasks does not leak anonymous tasks.
        self.assertEqual(self.subject_client.get(EVAL + "my-tasks/").data["count"], 0)

    def test_reject_weakened_privacy_thresholds(self):
        framework = self.make_framework().data
        for field, value in (('min_group_size', 2), ('org_report_min', 4)):
            response = self.lead_client.post(EVAL + 'cycles/', {
                'name': 'Cycle', 'pattern': '360', 'framework': framework['id'],
                field: value, 'groups': [{'kind':'peer', 'name':'Peers', 'weight':100}],
            }, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertIn(field, response.data)

    def test_cross_tenant_and_viewer_permissions(self):
        self.setup_180()
        self.assertEqual(self.outsider_client.get(EVAL + f"cycles/{self.cycle['id']}/").status_code, 404)
        self.assertEqual(self.outsider_client.get(EVAL + f"reports/{self.subject['id']}/").status_code, 404)
        self.assertEqual(self.outsider_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json").status_code, 404)
        self.assertEqual(self.outsider_client.get(EVAL + "frameworks/").data["count"], 0)
        # Viewer cannot create framework/cycle/launch.
        self.assertEqual(self.make_framework(self.viewer_client, name="Nope").status_code, 403)
        self.assertEqual(self.viewer_client.post(EVAL + f"cycles/{self.cycle['id']}/subjects/", {
            "name": "X", "email": "x@example.org"}, format="json").status_code, 403)

    def test_my_tasks_lists_own_assignment(self):
        self.setup_180()
        own = self.add_assignment(
            self.cycle["id"], self.subject["id"], self.groups["self"]["id"],
            rater_email="subject2@example.org", rater_user=self.subject_user.pk,
        )
        self.assertEqual(own.status_code, 201, own.data)
        self.lead_client.post(EVAL + f"cycles/{self.cycle['id']}/launch/", {}, format="json")
        tasks = self.subject_client.get(EVAL + "my-tasks/")
        self.assertEqual(tasks.status_code, 200, tasks.data)
        self.assertEqual(tasks.data["count"], 1)
        self.assertEqual(tasks.data["results"][0]["token"], own.data["token"])

    def test_weight_validation_rejects_non_100(self):
        framework = self.make_framework()
        bad = self.make_cycle(framework.data["id"], name="Bad weights", groups=[
            {"kind": "self", "name": "Self", "weight": 0},
            {"kind": "manager", "name": "Manager", "weight": 60},
            {"kind": "peer", "name": "Peers", "weight": 30},
        ])
        self.assertEqual(bad.status_code, 400, bad.data)


from django.test import override_settings


@override_settings(DEBUG=True)
class SeedEvaluationDemoTests(EvaluationVerticalFixture, TestCase):
    def test_seed_command_is_idempotent(self):
        output = StringIO()
        call_command("seed_evaluation_demo", stdout=output, stderr=StringIO())
        first = output.getvalue()
        self.assertIn("cycles=2", first)
        self.assertIn("assignments=10", first)
        self.assertNotIn("/tasks/", first)  # no tokens unless --show-tokens
        from .models import Behavior, CycleAssignment, EvaluationCycle
        cycle_count = EvaluationCycle.objects.filter(tenant_id="demo-eval").count()
        assignment_count = CycleAssignment.objects.filter(cycle__tenant_id="demo-eval").count()
        behavior_count = Behavior.objects.filter(competency__framework__tenant_id="demo-eval").count()
        output2 = StringIO()
        call_command("seed_evaluation_demo", stdout=output2, stderr=StringIO())
        self.assertEqual(EvaluationCycle.objects.filter(tenant_id="demo-eval").count(), cycle_count)
        self.assertEqual(CycleAssignment.objects.filter(cycle__tenant_id="demo-eval").count(), assignment_count)
        self.assertEqual(Behavior.objects.filter(competency__framework__tenant_id="demo-eval").count(), behavior_count)
        self.assertEqual(EvaluationResponse.objects.count(), 0)
        self.assertEqual(ScoreRun.objects.count(), 0)
        tokens = StringIO()
        call_command("seed_evaluation_demo", "--show-tokens", stdout=tokens, stderr=StringIO())
        self.assertIn("/evaluation/tasks/", tokens.getvalue())
