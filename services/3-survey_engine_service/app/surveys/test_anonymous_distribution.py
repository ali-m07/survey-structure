from uuid import uuid4

from django.test import TestCase
from rest_framework.test import APIClient

from .models import Participant, Survey, Submission, ResponseSession


class AnonymousDistributionTests(TestCase):
    def exercise(self, by_survey):
        client = APIClient()
        survey = Survey.objects.create(title='Feedback', tenant_id='a', status='active',
                                       settings={'anonymous':by_survey, 'invitation_only':True})
        person = Participant.objects.create(survey=survey, email='contact@example.org',
                                            token=str(uuid4()), is_anonymous=not by_survey)
        base = f'/api/v1/survey/public/surveys/{survey.pk}/'
        payload = {'token':person.token, 'response_id':str(uuid4()), 'answers':[]}
        self.assertEqual(client.get(base).status_code, 400)
        form = client.get(base, {'token':person.token})
        self.assertFalse(form.data['settings']['partial_responses']['enabled'])
        self.assertEqual(client.post(base+'open/',payload,format='json').status_code,204)
        self.assertEqual(client.post(base+'sessions/',payload,format='json').status_code,400)
        self.assertFalse(ResponseSession.objects.exists())
        self.assertEqual(client.post(base+'submit/',payload,format='json').status_code,201)
        person.refresh_from_db()
        self.assertIsNone(person.started_at)
        self.assertIsNone(person.completed_at)
        submission = Submission.objects.get()
        self.assertIsNone(submission.participant_id)
        self.assertIsNone(submission.ip_address)
        self.assertNotIn(person.token,str(submission.metadata))

    def test_survey_privacy(self):
        self.exercise(True)

    def test_personal_invitation_privacy(self):
        self.exercise(False)
