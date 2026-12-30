import secrets

from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from app.surveys.models import Webhook, WebhookDelivery
from app.surveys.services.webhooks import send_test_event

from .access import allowed_surveys, audit, organization_member, require_permission, tenant

DELIVERY_STATUSES = ('pending', 'sending', 'delivered', 'failed', 'dead')


def webhook_payload(hook):
    pending = hook.deliveries.filter(status='pending').count()
    dead = hook.deliveries.filter(status='dead').count()
    return {
        'id': hook.id,
        'url': hook.url,
        'enabled': hook.enabled,
        'masked_secret': hook.masked_secret(),
        'event_types': hook.event_types or [],
        'last_success_at': hook.last_success_at,
        'failure_count': hook.failure_count,
        'disabled_at': hook.disabled_at,
        'rotated_at': hook.rotated_at,
        'pending_count': pending,
        'dead_count': dead,
    }


def delivery_payload(delivery):
    return {
        'id': delivery.id,
        'event_id': str(delivery.event_id) if delivery.event_id else None,
        'event_type': delivery.event_type,
        'status': delivery.status,
        'attempts': delivery.attempts,
        'max_attempts': delivery.max_attempts,
        'next_attempt_at': delivery.next_attempt_at,
        'last_attempt_at': delivery.last_attempt_at,
        'response_status': delivery.response_status,
        'last_error': delivery.last_error or delivery.error,
        'delivered_at': delivery.delivered_at,
        'created_at': delivery.created_at,
        'submission': delivery.submission_id,
    }


def _readable_webhook(request, pk, write=False):
    """Scope a webhook to the caller's tenant and allowed surveys (write raises 403 for viewers)."""
    if write:
        organization_member(request, True)
    else:
        tenant(request)
    return get_object_or_404(
        Webhook.objects.select_related('survey'),
        pk=pk,
        survey__in=allowed_surveys(request, write),
    )


@api_view(['POST'])
def rotate_secret(request, pk):
    member = organization_member(request)
    hook = get_object_or_404(Webhook.objects.select_related('survey'), pk=pk, survey__tenant_id=member.tenant_id)
    if not allowed_surveys(request).filter(pk=hook.survey_id).exists():
        raise PermissionDenied('You do not have permission to perform this action.')
    require_permission(request, 'manage_integrations', hook.survey)
    hook.secret = secrets.token_urlsafe(32)
    hook.rotated_at = timezone.now()
    hook.save(update_fields=['secret', 'rotated_at'])
    audit(request, 'rotate.webhook', hook)
    return Response({
        'id': hook.id,
        'secret': hook.secret,
        'rotated_at': hook.rotated_at,
        'masked_secret': hook.masked_secret(),
    })


@api_view(['GET'])
def deliveries(request, pk):
    hook = _readable_webhook(request, pk)
    status = request.query_params.get('status', '').strip()
    queryset = hook.deliveries.select_related('submission').order_by('-created_at', '-id')
    if status and status != 'all':
        if status not in DELIVERY_STATUSES:
            raise ValidationError({'status': 'Unknown delivery status.'})
        queryset = queryset.filter(status=status)
    paginator = Paginator(queryset, 20)
    page = paginator.get_page(request.query_params.get('page', 1))
    return Response({
        'count': paginator.count,
        'page': page.number,
        'pages': paginator.num_pages,
        'results': [delivery_payload(delivery) for delivery in page.object_list],
    })


@api_view(['POST'])
@transaction.atomic
def replay_delivery(request, pk, delivery_id):
    hook = _readable_webhook(request, pk, write=True)
    require_permission(request, 'manage_integrations', hook.survey)
    delivery = get_object_or_404(WebhookDelivery.objects.select_for_update(), pk=delivery_id, webhook=hook)
    if delivery.status in ('delivered', 'sending'):
        return Response(
            {'detail': f'Cannot replay a delivery in status {delivery.status}.'},
            status=409,
        )
    now = timezone.now()
    delivery.status = 'pending'
    delivery.attempts = 0
    delivery.max_attempts = WebhookDelivery._meta.get_field('max_attempts').default
    delivery.next_attempt_at = now
    delivery.last_error = ''
    delivery.error = ''
    delivery.response_status = None
    delivery.delivered_at = None
    # event_id is preserved so consumers can deduplicate replays.
    delivery.save(update_fields=[
        'status', 'attempts', 'max_attempts', 'next_attempt_at', 'last_error', 'error',
        'response_status', 'delivered_at',
    ])
    audit(request, 'replay.webhook_delivery', delivery)
    return Response(delivery_payload(delivery))


@api_view(['POST'])
def test_webhook(request, pk):
    hook = _readable_webhook(request, pk, write=True)
    require_permission(request, 'manage_integrations', hook.survey)
    outcome = send_test_event(hook)
    return Response(outcome)
