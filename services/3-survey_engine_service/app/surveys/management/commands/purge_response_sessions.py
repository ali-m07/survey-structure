from django.core.management.base import BaseCommand
from django.utils import timezone

from app.surveys.models import ResponseSession
from app.surveys.services.settings_validation import partial_settings


def purge(now=None):
    """Abandon expired or over-retention partial sessions and clear their answers."""
    from datetime import timedelta
    now = now or timezone.now()
    cleared = 0
    for session in ResponseSession.objects.filter(status='partial').select_related('survey'):
        retention = timedelta(hours=partial_settings(session.survey.settings)['retention_hours'])
        expired = session.expires_at <= now
        stale = session.updated_at <= now - retention
        if expired or stale:
            session.answers = {}
            session.status = 'abandoned'
            session.save(update_fields=['answers', 'status', 'updated_at'])
            cleared += 1
    return cleared


class Command(BaseCommand):
    help = 'Abandon expired partial response sessions and discard their stored answers.'

    def handle(self, *args, **options):
        count = purge()
        self.stdout.write(f'Purged {count} response session(s).')
