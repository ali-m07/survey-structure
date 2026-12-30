import time
from datetime import timedelta
from django.core.management.base import BaseCommand,CommandError
from django.conf import settings
from django.utils import timezone
from app.surveys.models import Participant
from app.surveys.services.webhooks import process_due
from app.surveys.services.distribution_service import DistributionService
from app.surveys.apis.directory import deliver_pending
from app.surveys.services.cycle_schedule import activate_scheduled_cycles
from app.surveys.management.commands.purge_response_sessions import purge as purge_response_sessions
class Command(BaseCommand):
    help='Run persisted webhook and opt-in reminder jobs.'
    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true')
        parser.add_argument('--interval',type=int,default=30)
    def handle(self,*args,**options):
        if options['interval']<5: raise CommandError('Interval must be at least five seconds.')
        while True:
            try:
                activate_scheduled_cycles()
                deliver_pending()
                purge_response_sessions()
                process_due(limit=100)
                for item in Participant.objects.filter(invitation_batch=None,completed_at__isnull=True,survey__status='active',survey__settings__reminders_enabled=True).exclude(delivery_status='failed')[:100]:
                    days=item.survey.settings.get('reminder_days',7)
                    if not isinstance(days,int) or days<1: continue
                    if item.sent_at and item.sent_at<timezone.now()-timedelta(days=days): DistributionService().invite(item)
                self.stdout.write('Survey job cycle complete.')
            except Exception as exc: self.stderr.write(f'Survey job cycle failed: {exc}')
            if options['once']: break
            time.sleep(options['interval'])
