from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Participant, Survey


@override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
                   SURVEY_WEB_URL='https://survey.example.org')
class ReminderTests(TestCase):
    def setUp(self):
        self.survey = Survey.objects.create(title='Reminder', tenant_id='a', status='active')
        self.person = Participant.objects.create(survey=self.survey, token='invite', email='a@example.org',
            delivery_status='sent', sent_at=timezone.now() - timedelta(days=8))

    def dispatch(self, **kwargs):
        call_command('send_reminders', tenant='a', survey=self.survey.pk, stdout=StringIO(), **kwargs)

    @patch('app.surveys.services.distribution_service.send_mail')
    def test_overlapping_worker_and_retry(self, send):
        def during_delivery(*args, **kwargs):
            self.person.refresh_from_db()
            self.assertEqual(self.person.delivery_status, 'reminding')
            self.dispatch()
            return 1
        send.side_effect = during_delivery
        self.dispatch(dry_run=True)
        send.assert_not_called()
        self.dispatch()
        self.dispatch()
        send.assert_called_once()
        self.person.refresh_from_db()
        self.assertEqual(self.person.delivery_status, 'sent')

    @patch('app.surveys.services.distribution_service.send_mail')
    def test_completed_and_uncertain_deliveries_are_skipped(self, send):
        self.person.delivery_status = 'reminding'
        self.person.save()
        self.dispatch()
        self.person.delivery_status = 'sent'
        self.person.completed_at = timezone.now()
        self.person.save()
        self.dispatch()
        send.assert_not_called()
