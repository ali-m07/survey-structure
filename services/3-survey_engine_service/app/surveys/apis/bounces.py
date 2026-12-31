"""Provider delivery-event ingestion and outbox reconciliation (X-2)."""
import hashlib
import hmac
import json
import time

from django.conf import settings
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import DeliveryEvent, OutboxEvent, Participant
from app.surveys.services.delivery_outbox import reconcile_uncertain
from .access import allowed_surveys, audit, organization_member, require_permission

EVENT_KINDS = ('sent', 'bounced', 'complained', 'dropped')
EVENT_CHANNELS = ('email', 'graph')
TIMESTAMP_TOLERANCE_SECONDS = 300
MAX_EVENTS_PER_REQUEST = 1000
ERROR_TEXT_LIMIT = 500
PAGE_SIZE = 50


def _signature(secret, body):
    return hmac.new(secret.encode('utf-8'), body, hashlib.sha256).hexdigest()


def _bounded_detail(value):
    """Normalize provider detail into a bounded JSON object."""
    if isinstance(value, dict):
        return {'message': json.dumps(value, ensure_ascii=False)[:ERROR_TEXT_LIMIT]}
    if value is None:
        return {}
    return {'message': str(value)[:ERROR_TEXT_LIMIT]}


def _error_text(detail):
    return detail.get('message', '')[:ERROR_TEXT_LIMIT]


def _validate_event(raw, index):
    if not isinstance(raw, dict):
        raise ValidationError({index: 'Each event must be an object.'})
    external_id = raw.get('external_id')
    if not isinstance(external_id, str) or not external_id.strip() or len(external_id) > 255:
        raise ValidationError({index: 'Provide an external_id of up to 255 characters.'})
    kind = raw.get('kind')
    if kind not in EVENT_KINDS:
        raise ValidationError({index: f'Unknown event kind: {kind}.'})
    email = raw.get('email', '')
    if email and (not isinstance(email, str) or len(email) > 254):
        raise ValidationError({index: 'Provide a valid email.'})
    occurred_at = raw.get('occurred_at')
    if occurred_at is not None:
        parsed = parse_datetime(occurred_at) if isinstance(occurred_at, str) else None
        if not parsed or parsed.utcoffset() is None:
            raise ValidationError({index: 'occurred_at must be an ISO datetime with a UTC offset.'})
        occurred_at = parsed
    return {'external_id': external_id.strip(), 'kind': kind, 'email': (email or '').strip(),
            'occurred_at': occurred_at, 'detail': _bounded_detail(raw.get('detail'))}


@api_view(['POST'])
@permission_classes([AllowAny])
def delivery_events(request):
    """Ingest provider delivery feedback (sends, bounces, complaints, drops).

    Public endpoint authenticated by HMAC: ``X-Delivery-Signature`` is the
    hex HMAC-SHA256 of the raw request body keyed with
    ``settings.DELIVERY_WEBHOOK_SECRET`` and ``X-Delivery-Timestamp`` must be
    a unix timestamp within five minutes of now. Events are idempotent on
    ``(channel, external_id)``; responses contain counts only, never
    participant data. Bounces and complaints suppress future sends for every
    participant with that email address.
    """
    secret = settings.DELIVERY_WEBHOOK_SECRET
    if not secret:
        return Response({'detail': 'Delivery event ingestion is not configured.'}, status=503)
    body = request.body
    signature = request.headers.get('X-Delivery-Signature', '')
    if not signature or not hmac.compare_digest(signature, _signature(secret, body)):
        return Response({'detail': 'Invalid delivery event signature.'}, status=403)
    timestamp = request.headers.get('X-Delivery-Timestamp', '')
    try:
        if abs(time.time() - int(timestamp)) > TIMESTAMP_TOLERANCE_SECONDS:
            raise ValueError
    except (TypeError, ValueError):
        raise ValidationError({'X-Delivery-Timestamp': 'Provide a fresh unix timestamp.'})
    try:
        payload = json.loads(body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError({'body': 'Provide a JSON body.'})
    if not isinstance(payload, dict):
        raise ValidationError({'body': 'Provide a JSON object.'})
    channel = payload.get('channel')
    if channel not in EVENT_CHANNELS:
        raise ValidationError({'channel': 'Channel must be email or graph.'})
    raw_events = payload.get('events', payload)
    if isinstance(raw_events, dict):
        raw_events = [raw_events]
    if not isinstance(raw_events, list) or not raw_events:
        raise ValidationError({'events': 'Provide at least one event.'})
    if len(raw_events) > MAX_EVENTS_PER_REQUEST:
        raise ValidationError({'events': f'At most {MAX_EVENTS_PER_REQUEST} events per request.'})
    events = [_validate_event(raw, index) for index, raw in enumerate(raw_events)]

    created = duplicates = affected = 0
    with transaction.atomic():
        for event in events:
            _, newly = DeliveryEvent.objects.get_or_create(
                channel=channel, external_id=event['external_id'],
                defaults={'kind': event['kind'], 'email': event['email'],
                         'detail': event['detail'], 'occurred_at': event['occurred_at']},
            )
            if not newly:
                duplicates += 1
                continue
            created += 1
            if event['kind'] in ('bounced', 'complained') and event['email']:
                # Suppress every participant with this email (all surveys in
                # the tenant); a bounced address must not be mailed again.
                affected += Participant.objects.filter(
                    email__iexact=event['email'],
                ).update(delivery_status=event['kind'], delivery_error=_error_text(event['detail']))
    return Response({'created': created, 'duplicates': duplicates, 'participants_updated': affected})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def participant_delivery_events(request, pk):
    """List recent delivery events for this survey's participant emails."""
    survey = get_object_or_404(allowed_surveys(request), pk=pk)
    require_permission(request, 'view_invitations', survey)
    try:
        page = int(request.query_params.get('page', 1))
    except ValueError:
        page = 0
    if not 1 <= page <= 1000000:
        raise ValidationError({'page': 'Invalid page.'})
    emails = set()
    for email in survey.participants.values_list('email', flat=True).iterator():
        emails.add(email)
        emails.add(email.casefold())
    pool = DeliveryEvent.objects.filter(email__in=emails).order_by('-id')
    counts = {kind: pool.filter(kind=kind).count() for kind in EVENT_KINDS}
    start = (page - 1) * PAGE_SIZE
    rows = list(pool.values('id', 'channel', 'external_id', 'kind', 'email',
                            'occurred_at', 'created_at')[start:start + PAGE_SIZE])
    return Response({'count': pool.count(), 'counts': counts, 'results': rows},
                    headers={'Cache-Control': 'private, no-store'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def reconcile_uncertain_events(request):
    """Resolve an outbox row with an uncertain outcome (admin action).

    A transport failure raised after the message may have been accepted is
    never retried automatically. An organization admin confirms the real
    outcome here: ``delivered`` (the recipient received the message) or
    ``dead`` (it was not delivered).
    """
    member = organization_member(request)
    if member.role != 'admin':
        raise PermissionDenied('Only organization admins may reconcile deliveries.')
    data = request.data if isinstance(request.data, dict) else {}
    event = get_object_or_404(OutboxEvent, pk=data.get('id'), tenant_id=member.tenant_id)
    resolution = data.get('resolution')
    if resolution not in ('delivered', 'dead'):
        raise ValidationError({'resolution': 'Reconcile as delivered or dead.'})
    note = data.get('note', '')
    if not isinstance(note, str) or len(note) > 500:
        raise ValidationError({'note': 'Provide a note of up to 500 characters.'})
    event = reconcile_uncertain(event, resolution, note)
    audit(request, 'reconcile.outbox_event', event)
    return Response({'id': event.pk, 'status': event.status, 'outcome': event.outcome,
                     'channel': event.channel, 'dedupe_key': event.dedupe_key})
