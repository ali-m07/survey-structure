from django.core.management.base import BaseCommand
from app.surveys.services.webhooks import process_due
class Command(BaseCommand):
    help='Deliver pending/failed webhooks; schedule regularly. Each delivery has a stable ID and at most five attempts.'
    def handle(self,*args,**kwargs):
        process_due(limit=100)
