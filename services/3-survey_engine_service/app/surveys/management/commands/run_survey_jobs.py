import time
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand,CommandError
from app.surveys.services import webhooks
from app.surveys.services.delivery_outbox import enqueue_due_reminders, process_due, recover_stuck
from app.surveys.services.cycle_schedule import activate_scheduled_cycles
from app.surveys.apis.directory import deliver_pending
from app.surveys.management.commands.purge_response_sessions import purge as purge_response_sessions
from app.surveys.services.retention import purge_expired
class Command(BaseCommand):
    help='Run outbox delivery, webhook, reminder and lifecycle jobs.'
    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true')
        parser.add_argument('--interval',type=int,default=30)
    def handle(self,*args,**options):
        if options['interval']<5: raise CommandError('Interval must be at least five seconds.')
        next_cleanup = 0
        while True:
            if settings.SURVEY_UPLOAD_ROOT and time.monotonic() >= next_cleanup:
                try:
                    call_command('cleanup_response_uploads', stdout=self.stdout)
                except Exception as exc:
                    self.stderr.write(f'Upload cleanup failed: {exc}')
                    next_cleanup = time.monotonic() + 300
                else:
                    next_cleanup = time.monotonic() + 3600
            try:
                activate_scheduled_cycles()
                deliver_pending()
                purge_response_sessions()
                purge_expired()
                # Outbox queue recovery first: revive claimed rows whose worker
                # lease expired and dead-letter the exhausted ones, then drain
                # due rows through the channel handlers.
                recovered = recover_stuck()
                delivered = process_due(limit=100)
                reminders = enqueue_due_reminders(limit=100)
                # Reminder rows enqueued above are delivered by the next cycle's
                # process_due; webhooks keep their own worker queue.
                webhooks_due = len(webhooks.process_due(limit=100))
                self.stdout.write(f'Survey job cycle complete: recovered={recovered}, outbox={len(delivered)}, reminders_enqueued={reminders}, webhooks={webhooks_due}.')
            except Exception as exc: self.stderr.write(f'Survey job cycle failed: {exc}')
            if options['once']: break
            time.sleep(options['interval'])
