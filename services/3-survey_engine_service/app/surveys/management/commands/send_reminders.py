from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from app.surveys.models import Participant
from app.surveys.services.distribution_service import DistributionService
class Command(BaseCommand):
    help='Send reminders to incomplete invited participants; explicit invocation sends email.'
    def add_arguments(self,parser):
        parser.add_argument('--days',type=int,default=7)
        parser.add_argument('--tenant',required=True)
        parser.add_argument('--survey',type=int,required=True)
        parser.add_argument('--dry-run',action='store_true')
    def handle(self,*args,**options):
        cutoff=timezone.now()-timedelta(days=max(1,options['days']))
        participants=Participant.objects.filter(invitation_batch=None, survey_id=options['survey'],survey__tenant_id=options['tenant'],survey__status='active',completed_at__isnull=True,sent_at__lte=cutoff,delivery_status="sent")
        participants = participants.filter(is_anonymous=False, declined_at=None)
        for item in participants.select_related('survey').iterator():
            if item.survey.settings.get('anonymous') is True:
                continue
            if options['dry_run']: self.stdout.write(str(item.id))
            else:
                # Recheck eligibility and claim this exact send interval in one write.
                # An interrupted SMTP call has unknown delivery status, so do not
                # automatically resend until an operator reconciles the claim.
                claimed = participants.filter(pk=item.pk, sent_at=item.sent_at).update(
                    delivery_status='reminding'
                )
                if not claimed:
                    continue
                item.delivery_status = 'reminding'
                DistributionService().invite(item)
                self.stdout.write(f'{item.id}: {item.delivery_status}')
