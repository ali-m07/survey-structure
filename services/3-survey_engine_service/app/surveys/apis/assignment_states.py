"""Token task transitions. Serialize writes in cycle, assignment order."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent, EvaluationCycle
from .access import organization_member, require_org_permission

PENDING = ('invited', 'seen', 'in_progress')


def transition(item, status, actor=None):
    """The caller holds the lock. Opening a link is not proof of identity."""
    previous = item.status
    if item.cycle.identity_mode == 'anonymous':
        item.status = status
        item.save(update_fields=['status'])
        return
    fields = ['status', 'updated_at']
    if status in ('seen', 'in_progress') and not item.opened_at:
        item.opened_at = timezone.now()
        fields.append('opened_at')
    timestamp = {'in_progress': 'started_at', 'submitted': 'submitted_at',
                 'declined': 'declined_at'}.get(status)
    if timestamp:
        setattr(item, timestamp, timezone.now())
        fields.append(timestamp)
    if status == 'declined':
        fields.append('decline_reason')
    item.status = status
    item.save(update_fields=fields)
    AuditEvent.objects.create(
        tenant_id=item.cycle.tenant_id, user=actor,
        action=f'evaluation.assignment.{status}', object_id=str(item.pk),
        detail={'cycle_id': item.cycle_id, 'previous': previous, 'status': status},
    )


def expire_pending(cycle):
    for item in cycle.assignments.select_for_update().filter(status__in=PENDING).iterator():
        transition(item, 'expired')


def locked_task(token):
    cycle = EvaluationCycle.objects.select_for_update(of=('self',)).filter(
        assignments__token=token, space__isnull=True
    ).first()
    item = cycle and cycle.assignments.select_for_update().filter(token=token).first()
    if not item:
        raise ValidationError('Invalid task token.')
    return item


def blocked(item):
    if item.status in ('revoked', 'expired'):
        return Response({'detail': 'This task is no longer available.'}, status=410)
    cycle = item.cycle
    if item.round_number != cycle.revision:
        return Response({'detail': 'This task is no longer available.'}, status=410)
    now = timezone.now()
    if cycle.status != 'open' or (cycle.starts_at and cycle.starts_at > now):
        return Response({'detail': 'This cycle is not open.'}, status=410)
    if cycle.ends_at and cycle.ends_at <= now:
        if item.status in PENDING:
            transition(item, 'expired')
        return Response({'detail': 'This cycle is closed.'}, status=410)


@api_view(['POST'])
@permission_classes([AllowAny])
@transaction.atomic
def task_start(request, token):
    item = locked_task(token)
    unavailable = blocked(item)
    if unavailable:
        return unavailable
    if item.status not in PENDING:
        return Response({'detail': 'This task has ended.'}, status=409)
    if item.status != 'in_progress':
        transition(item, 'in_progress')
    return Response({'status': item.status})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def assignment_revoke(request, pk, assignment_id):
    member = organization_member(request, True)
    cycle = get_object_or_404(EvaluationCycle.objects.select_for_update(),
                              tenant_id=member.tenant_id, pk=pk, space__isnull=True)
    require_org_permission(request, 'publish_surveys')
    item = get_object_or_404(cycle.assignments.select_for_update(), pk=assignment_id)
    if item.status in PENDING:
        transition(item, 'revoked', request.user)
    elif item.status != 'revoked':
        return Response({'detail': 'This task has ended.'}, status=409)
    return Response({'status': item.status})
