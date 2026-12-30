from . import test_evaluation_api as base
from .models import SpaceMembership, AuditEvent


class PlanTests(base.TestCase):
    url = base.EvaluationFlow.url
    login = base.EvaluationFlow.login
    launch = base.EvaluationFlow.launch
    rate = base.EvaluationFlow.rate
    post = base.EvaluationFlow.post

    def setUp(self):
        base.EvaluationFlow.setUp(self)
        self.launch()
        self.rate('employee', 4)
        self.rate('manager', 3)
        for who, step in [('lead','compute'), ('reviewer','approve'), ('lead','release')]:
            self.login(who)
            self.assertEqual(self.post(self.base + step + '/').status_code, 200)
        self.login('employee')
        self.plan = self.base + 'plan/'
        self.report = self.base + 'report/'
        self.assertEqual(self.post(self.plan, {'title':'Listen', 'private_note':'do not disclose',
            'behavior_code':'Ask before advising', 'baseline':'weekly', 'target':'daily',
            'owner_name':'Employee', 'resources':'Book', 'evidence':'meeting log'}).status_code, 204)
        self.goal = self.client.get(self.report).data['actions'][0]
        self.pk = self.goal['id']

    def test_edit_checkins_and_limit(self):
        self.assertLess(self.goal['check_in_30'], self.goal['check_in_60'])
        self.assertLess(self.goal['check_in_60'], self.goal['check_in_90'])
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'check_in_30':'2200-01-02'}).status_code, 400)
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'baseline':'fortnightly'}).status_code, 204)
        self.assertEqual(self.client.get(self.report).data['actions'][0]['baseline'], 'fortnightly')
        for n in [204, 204, 400]:
            self.assertEqual(self.post(self.plan, {'title':'Goal'}).status_code, n)
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'status':'completed'}).status_code, 204)
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'target':'edit'}).status_code, 404)
        self.assertEqual(self.post(self.plan, {'title':'Next'}).status_code, 204)

    def test_scope_and_private_note(self):
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'coach':self.accounts['outside'].pk}).status_code, 404)
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'coach':self.accounts['p1'].pk}).status_code, 204)
        for who in ['lead', 'reviewer', 'manager', 'p2']:
            self.login(who)
            self.assertEqual(self.client.get(self.url).data['feedback'], [])
            self.assertEqual(self.client.get(self.report).status_code, 403)
        self.login('p1')
        tasks = self.client.get(self.url).data['feedback']
        self.assertEqual(tasks[0]['evidence'], 'meeting log')
        self.assertNotIn('private_note', tasks[0])
        self.assertEqual(self.post(self.plan, {'id':self.pk, 'target':'fake'}).status_code, 403)
        body = {'id':self.pk,'feedback':'Keep going',
                'feedback_requested_at':tasks[0]['feedback_requested_at']}
        self.assertEqual(self.post(self.base+'feedback/',body).status_code, 204)
        self.assertEqual(self.post(self.base+'feedback/',body).status_code, 404)
        self.login('employee')
        self.assertEqual(self.client.get(self.report).data['actions'][0]['feedback'],'Keep going')
        self.assertNotIn('do not disclose',str(list(AuditEvent.objects.values_list('detail',flat=True))))

    def test_lost_workspace_access(self):
        self.post(self.plan, {'id':self.pk,'coach':self.accounts['p1'].pk})
        self.login('p1')
        SpaceMembership.objects.filter(space=self.space, membership__user=self.accounts['p1']).delete()
        self.assertEqual(self.client.get(self.url).data['feedback'], [])
        self.assertEqual(self.post(self.base+'feedback/', {'id':self.pk,'feedback':'x'}).status_code,404)

    def test_revocation_removes_coaching_requests(self):
        self.post(self.plan, {'id': self.pk, 'coach': self.accounts['p1'].pk})
        self.login('lead')
        self.assertEqual(self.post(self.base+'revoke/', {'reason':'Correction'}).status_code, 200)
        self.login('p1')
        self.assertEqual(self.client.get(self.url).data['feedback'], [])
