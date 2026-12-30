from django.test import TestCase

from . import test_evaluation_api


class CycleNoticeTests(TestCase):
    setUp = test_evaluation_api.EvaluationFlow.setUp
    login = test_evaluation_api.EvaluationFlow.login
    post = test_evaluation_api.EvaluationFlow.post
    launch = test_evaluation_api.EvaluationFlow.launch
    url = test_evaluation_api.EvaluationFlow.url

    def test_paused_and_cancelled_notices_visible_only_to_assigned_users(self):
        self.launch()
        paused = self.post(self.base + 'pause/', {'reason': 'Review timing'})
        self.assertEqual(paused.status_code, 200)
        self.login('manager')
        inbox = self.client.get(self.url).data
        self.assertFalse(inbox['tasks'])
        self.assertEqual(inbox['notices'][0]['status'], 'paused')
        self.login('p1')
        self.assertFalse(self.client.get(self.url).data['notices'])
        self.login('lead')
        cancelled = self.post(self.base + 'cancel/', {'reason': 'New cycle planned'})
        self.assertEqual(cancelled.status_code, 200)
        self.login('manager')
        self.assertEqual(self.client.get(self.url).data['notices'][0]['status'], 'cancelled')
