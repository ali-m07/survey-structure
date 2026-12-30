from uuid import uuid4

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Participant, Survey, Question, Section
from .services.tracking import state_counts


class InvitationEvents(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.survey = Survey.objects.create(title='Events', tenant_id='a', status='active')
        self.p = Participant.objects.create(survey=self.survey, email='a@example.org', token='invitation')
        self.base = f'/api/v1/survey/public/surveys/{self.survey.pk}/'
        self.payload = {'token':self.p.token, 'response_id':str(uuid4()), 'consent':True}

    def test_scanner_save_and_decline(self):
        q = Question.objects.create(section=Section.objects.create(survey=self.survey, title='Page'),
                                    question_type='text', question_text='Name')
        self.assertEqual(self.client.get(self.base, {'token':self.p.token}).status_code, 200)
        self.p.refresh_from_db()
        self.assertIsNotNone(self.p.received_at)
        self.assertIsNone(self.p.started_at)
        self.assertEqual(self.client.post(self.base+'open/',self.payload,format='json').status_code,204)
        result = self.client.post(self.base+'sessions/',self.payload,format='json')
        self.assertEqual(result.status_code,201,result.data)
        url = self.base+'sessions/'+self.payload['response_id']+'/'
        headers = {'HTTP_X_RESUME_TOKEN':result.data['resume_token']}
        saved = self.client.put(url, {'answers':{str(q.pk):'Draft'}}, format='json', **headers)
        self.assertEqual(saved.status_code,200,saved.data)
        self.p.refresh_from_db()
        self.assertIsNotNone(self.p.started_at)
        self.assertIsNotNone(self.p.first_saved_at)
        self.assertEqual(self.client.post(self.base+'decline/',self.payload,format='json').status_code,400)
        self.payload['confirm'] = True
        self.assertEqual(self.client.post(self.base+'decline/',self.payload,format='json').status_code,204)
        self.assertEqual(state_counts(self.survey)['states']['declined'],1)
        self.assertEqual(self.p.response_sessions.get().answers,{})
        self.assertEqual(self.client.get(url,**headers).status_code,410)
        self.assertEqual(self.client.post(self.base+'submit/',dict(self.payload,answers=[]),format='json').status_code,400)

    def test_revoked_invites_are_unusable(self):
        self.p.delivery_status='revoked'
        self.p.save()
        self.assertEqual(self.client.get(self.base,{'token':self.p.token}).status_code,400)
