from django.test import TestCase

from .models import InvitationCampaign, Participant, Space, Survey
from .test_authoring import AuthoringFixture


class AudienceSegmentTests(AuthoringFixture, TestCase):
    def test_cross_survey_reuse_preview_and_duplicate_import(self):
        campaign = InvitationCampaign.objects.create(survey=self.survey, name='Original')
        Participant.objects.create(survey=self.survey, campaign=campaign, email='a@example.org')
        Participant.objects.create(survey=self.survey, campaign=campaign, email='private@example.org', is_anonymous=True)
        source = self.url + 'audience-segments/?campaign=' + str(campaign.pk)
        saved = self.client.post(source, {'action': 'save', 'name': 'Team'}, format='json')
        self.assertEqual(saved.status_code, 201, saved.data)
        target = Survey.objects.create(title='Target', tenant_id='a', created_by_id=str(self.user.pk))
        destination = InvitationCampaign.objects.create(survey=target, name='Follow-up')
        url = f'/api/v1/survey/surveys/{target.pk}/audience-segments/?campaign={destination.pk}'
        data = {'action': 'preview', 'id': saved.data['id']}
        self.assertEqual(self.client.post(url, data, format='json').data, {'new': 1, 'existing': 0})
        self.assertFalse(destination.participants.exists())
        data['action'] = 'apply'
        self.assertEqual(self.client.post(url, data, format='json').data, {'new': 1, 'existing': 0})
        self.assertEqual(self.client.post(url, data, format='json').data, {'new': 0, 'existing': 1})
        self.assertIsNone(target.participants.get().token)
        self.assertEqual(target.participants.get().email, 'a@example.org')
        private = Space.objects.create(tenant_id='a', name='Other space')
        target.space = private
        target.save()
        response = self.client.post(url, data, format='json')
        self.assertIn(response.status_code, (403, 404))
