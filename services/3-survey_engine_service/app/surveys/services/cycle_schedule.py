from django.db import transaction
from django.utils import timezone

from app.surveys.models import AuditEvent, EvaluationCycle
from app.surveys.apis.assignment_states import expire_pending


@transaction.atomic
def activate_scheduled_cycles():
    now = timezone.now()
    cycles = EvaluationCycle.objects.select_for_update(skip_locked=True).filter(
        space__isnull=True, status='scheduled', starts_at__lte=now,
    ).order_by('pk')[:100]
    for cycle in cycles:
        cycle.status = 'closed' if cycle.ends_at and cycle.ends_at <= now else 'open'
        cycle.save(update_fields=['status', 'updated_at'])
        if cycle.status == 'closed':
            expire_pending(cycle)
        AuditEvent.objects.create(
            tenant_id=cycle.tenant_id, action=f'evaluation.cycle.{cycle.status}',
            object_id=str(cycle.pk),
            detail={'cycle_id': cycle.pk, 'previous': 'scheduled', 'status': cycle.status},
        )
