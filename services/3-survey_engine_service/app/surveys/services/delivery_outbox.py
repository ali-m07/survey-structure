"""Transactional outbox for invitation delivery (B-6, X-2).

Producers write ``OutboxEvent`` rows in the same transaction as the state
change that caused them; the jobs loop claims rows atomically and delivers
them through a channel handler registry. Consumers deduplicate on
``(channel, dedupe_key)`` so a retried invitation never sends twice.
"""
import random
import smtplib
import socket
from datetime import timedelta

import requests
from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.html import strip_tags
from rest_framework.exceptions import ValidationError

from app.surveys.models import OutboxEvent, Participant
from app.surveys.services import distribution_service
from app.surveys.services.directory import capabilities
from app.surveys.services.distribution_service import DistributionService, invitation_html

TERMINAL_STATUSES = ('delivered', 'dead')
RETRY_BASE_SECONDS = 30
RETRY_CAP_SECONDS = 3600
RETRY_JITTER_SECONDS = 10

# Transport failures raised AFTER the message may have been accepted by the
# server (timeout or lost connection mid-RCPT). A blind retry could deliver
# twice, so these become 'uncertain' rows that only reconciliation resolves.
UNCERTAIN_EXCEPTIONS = (
    TimeoutError, socket.timeout, ConnectionError, smtplib.SMTPServerDisconnected,
    requests.exceptions.Timeout, requests.exceptions.ConnectionError,
)

# Participant states that must never receive another message (X-2).
SUPPRESSED_STATUSES = ('bounced', 'complained', 'revoked')


class AlreadyDelivered(Exception):
    """The dedupe key already reached a terminal state; never enqueue a resend."""

    def __init__(self, event):
        self.event = event
        super().__init__(f'Outbox event {event.pk} already {event.status}.')


class PermanentDeliveryError(Exception):
    """The delivery can never succeed; the row is dead-lettered, not retried."""


def enqueue(channel, dedupe_key, payload, tenant_id, max_attempts=5):
    """Create an outbox row inside the caller's transaction (idempotent).

    Re-enqueuing an existing ``(channel, dedupe_key)`` reuses the
    non-terminal row; a terminal (delivered or dead) row raises
    :class:`AlreadyDelivered` so a retried invitation never sends twice.
    Reusing a failed row resets its next attempt so an explicit operator
    retry is delivered promptly — uncertain rows keep their reconciliation
    hold. Returns ``(event, created)``.
    """
    event, created = OutboxEvent.objects.get_or_create(
        channel=channel, dedupe_key=dedupe_key,
        defaults={'tenant_id': tenant_id, 'payload': payload or {},
                  'max_attempts': max_attempts, 'status': 'pending',
                  'next_attempt_at': timezone.now()},
    )
    if created:
        return event, True
    if event.status in TERMINAL_STATUSES:
        raise AlreadyDelivered(event)
    if event.status == 'failed':
        OutboxEvent.objects.filter(pk=event.pk, status='failed').exclude(
            outcome='uncertain').update(next_attempt_at=timezone.now())
        event.refresh_from_db()
    return event, False


def _claim_one(pk, now):
    """Conditionally claim a single due row; the update is the authority."""
    return bool(OutboxEvent.objects.filter(
        pk=pk, status__in=('pending', 'failed'), attempts__lt=F('max_attempts'),
        next_attempt_at__lte=now,
    ).update(status='claimed', attempts=F('attempts') + 1,
             claimed_at=now, last_attempt_at=now))


def claim_due(limit=100, now=None):
    """Atomically claim due rows for this worker.

    A row is due when it is ``pending`` or ``failed``, still has attempts
    left and its next attempt is not in the future. Uses SELECT FOR UPDATE
    SKIP LOCKED where the backend supports it and a transaction plus
    conditional status update otherwise (the webhook worker pattern), so two
    workers never claim the same attempt.
    """
    now = now or timezone.now()
    due = (OutboxEvent.objects.filter(
        status__in=('pending', 'failed'), attempts__lt=F('max_attempts'),
        next_attempt_at__lte=now,
    ).order_by('next_attempt_at', 'id'))
    claimed_ids = []
    if connection.features.has_select_for_update_skip_locked:
        with transaction.atomic():
            candidates = list(due.select_for_update(skip_locked=True).values_list('pk', flat=True)[:limit])
            for pk in candidates:
                if _claim_one(pk, now):
                    claimed_ids.append(pk)
    else:
        candidates = list(due.values_list('pk', flat=True)[:limit])
        for pk in candidates:
            with transaction.atomic():
                if _claim_one(pk, now):
                    claimed_ids.append(pk)
    return list(OutboxEvent.objects.filter(pk__in=claimed_ids, status='claimed').order_by('id'))


def mark_delivered(event, outcome='delivered', now=None):
    """Record a successful delivery of a claimed row."""
    now = now or timezone.now()
    OutboxEvent.objects.filter(pk=event.pk, status='claimed').update(
        status='delivered', delivered_at=now, next_attempt_at=timezone.now(),
        outcome=outcome or 'delivered', error='',
    )
    event.refresh_from_db()
    return event


def backoff_delay(attempts, random_fn=None):
    """Exponential backoff with jitter: min(30 * 2**(attempts-1), 3600) + jitter(0..10)."""
    random_fn = random_fn or random.uniform
    exponent = max(int(attempts) - 1, 0)
    delay = min(RETRY_BASE_SECONDS * (2 ** exponent), RETRY_CAP_SECONDS)
    return delay + random_fn(0, RETRY_JITTER_SECONDS)


def mark_failed(event, error, retry=True, outcome='', random_fn=None, now=None):
    """Record a failed attempt with bounded error text.

    ``retry=False`` dead-letters the row; ``outcome='uncertain'`` leaves it
    failed without a next attempt because the message may already have been
    accepted — only explicit reconciliation may resolve it.
    """
    now = now or timezone.now()
    error = str(error or '')[:2000]
    if outcome == 'uncertain':
        # No retry until an operator reconciles: the message may already have
        # been accepted, so a fresh send could deliver twice.
        status, next_attempt_at = 'failed', now + timedelta(days=365)
    elif retry and event.attempts < event.max_attempts:
        status = 'failed'
        next_attempt_at = now + timedelta(seconds=backoff_delay(event.attempts, random_fn))
    else:
        status, next_attempt_at = 'dead', now + timedelta(days=365)
    OutboxEvent.objects.filter(pk=event.pk, status='claimed').update(
        status=status, next_attempt_at=next_attempt_at, outcome=outcome, error=error,
    )
    event.refresh_from_db()
    return event


def recover_stuck(older_than_minutes=10, now=None):
    """Return claimed rows whose worker lease expired to the queue.

    Attempts are unchanged: the stuck attempt already counted. Rows that
    exhausted ``max_attempts`` are dead-lettered instead of revived.
    Returns the number of rows handled.
    """
    now = now or timezone.now()
    cutoff = now - timedelta(minutes=older_than_minutes)
    expired = OutboxEvent.objects.filter(status='claimed', claimed_at__lte=cutoff)
    dead = expired.filter(attempts__gte=F('max_attempts')).update(
        status='dead', next_attempt_at=now, claimed_at=None,
        error='Worker lease expired on the final attempt.',
    )
    revived = expired.filter(attempts__lt=F('max_attempts')).update(
        status='pending', next_attempt_at=now, claimed_at=None,
    )
    return dead + revived


def reconcile_uncertain(event, resolution, note=''):
    """Resolve an uncertain row after operator confirmation.

    ``delivered`` requires positive confirmation that the recipient received
    the message; ``dead`` records that it was not delivered. Either way the
    original error text is preserved alongside the operator note.
    """
    event.refresh_from_db()
    if event.status != 'failed' or event.outcome != 'uncertain':
        raise ValidationError('Only failed deliveries with an uncertain outcome can be reconciled.')
    if resolution not in ('delivered', 'dead'):
        raise ValidationError({'resolution': 'Reconcile as delivered or dead.'})
    error = (str(note or '') + ' | ' + event.error).strip(' |')[:2000]
    if resolution == 'delivered':
        OutboxEvent.objects.filter(pk=event.pk, status='failed', outcome='uncertain').update(
            status='delivered', delivered_at=timezone.now(), next_attempt_at=timezone.now(),
            outcome='reconciled', error=error,
        )
    else:
        OutboxEvent.objects.filter(pk=event.pk, status='failed', outcome='uncertain').update(
            status='dead', next_attempt_at=timezone.now(),
            outcome='reconciled', error=error,
        )
    event.refresh_from_db()
    return event


def _invitation_participant(event):
    """Load the payload participant or dead-letter the row with a clear error."""
    payload = event.payload or {}
    participant = (Participant.objects.select_related('survey')
                   .filter(pk=payload.get('participant_id')).first())
    if participant is None:
        raise PermanentDeliveryError('Participant no longer exists.')
    if participant.declined_at or participant.completed_at:
        raise PermanentDeliveryError('Recipient declined or already completed the survey.')
    if participant.delivery_status in SUPPRESSED_STATUSES:
        raise PermanentDeliveryError(
            f'Recipient delivery status is {participant.delivery_status}.')
    return participant


def _record_delivery(participant, status, now=None):
    """Update participant delivery state without overriding a concurrent change."""
    now = now or timezone.now()
    Participant.objects.filter(pk=participant.pk).exclude(
        delivery_status__in=SUPPRESSED_STATUSES,
    ).update(delivery_status=status, delivery_error='', sent_at=now)


def _record_failure(participant, exc):
    Participant.objects.filter(pk=participant.pk).exclude(
        delivery_status__in=SUPPRESSED_STATUSES,
    ).update(delivery_status='failed', delivery_error=type(exc).__name__)


def _invitation_link(participant, body):
    """Build the personal link and message HTML; missing links are permanent."""
    service = DistributionService()
    try:
        link = service.generate_survey_link(participant)
    except ValidationError as exc:
        raise PermanentDeliveryError(str(exc)) from exc
    html = invitation_html(participant.survey, body, link) if body else None
    return link, html


def _deliver_email(event, now=None):
    """Send one invitation payload ``{participant_id, body?, provider}`` by SMTP."""
    participant = _invitation_participant(event)
    payload = event.payload or {}
    link, html = _invitation_link(participant, payload.get('body'))
    survey = participant.survey
    body = payload.get('body')
    plain = strip_tags(body) if body else survey.description
    try:
        sent = distribution_service.send_mail(
            survey.title, f'{plain}\n\n{link}', settings.DEFAULT_FROM_EMAIL,
            [participant.email], fail_silently=False, html_message=html,
        )
        if sent != 1:
            raise RuntimeError('Email backend did not accept the message.')
    except Exception as exc:
        _record_failure(participant, exc)
        raise
    status = 'sent' if 'smtp' in settings.EMAIL_BACKEND else 'test_transport'
    _record_delivery(participant, status, now)
    return status


def _deliver_graph(event, now=None):
    """Send one invitation payload through Microsoft Graph when configured."""
    participant = _invitation_participant(event)
    if not capabilities(participant.survey.tenant_id)['entra']['mail']:
        # No fake success: the row fails with a clear configuration error.
        raise RuntimeError(
            'Microsoft Graph delivery is not configured for this organization '
            '(ENTRA_TENANT_ID, ENTRA_CLIENT_ID, ENTRA_CLIENT_SECRET, GRAPH_SENDER).')
    payload = event.payload or {}
    link, html = _invitation_link(participant, payload.get('body'))
    try:
        distribution_service.graph_send(participant.email, participant.survey.title, html)
    except Exception as exc:
        _record_failure(participant, exc)
        raise
    _record_delivery(participant, 'sent', now)
    return 'sent'


CHANNEL_HANDLERS = {'email': _deliver_email, 'graph': _deliver_graph}


def process_due(limit=100, now=None, random_fn=None):
    """Claim due rows and deliver each through its channel handler.

    Unknown channels and permanently undeliverable rows are dead-lettered;
    transport failures that may have been accepted after the fact become
    'uncertain' rows that are never auto-retried; every other failure is
    retried with backoff until ``max_attempts``.
    """
    now = now or timezone.now()
    results = []
    for event in claim_due(limit=limit, now=now):
        handler = CHANNEL_HANDLERS.get(event.channel)
        try:
            if handler is None:
                mark_failed(event, f'Unknown delivery channel: {event.channel}', retry=False, now=now)
            else:
                mark_delivered(event, handler(event, now=now), now=now)
        except PermanentDeliveryError as exc:
            mark_failed(event, str(exc), retry=False, now=now)
        except UNCERTAIN_EXCEPTIONS as exc:
            mark_failed(event, f'{type(exc).__name__}: {exc}', outcome='uncertain', now=now)
        except Exception as exc:
            mark_failed(event, f'{type(exc).__name__}: {exc}', retry=True, random_fn=random_fn, now=now)
        results.append(event)
    return results


def enqueue_due_reminders(limit=100, now=None):
    """Enqueue due reminders into the outbox instead of sending directly.

    One row per participant and reminder day: the dedupe key
    ``reminder:{participant.pk}:{day}`` uses the calendar day of the send the
    reminder answers, so a failed reminder is retried by the outbox without
    the loop enqueueing a duplicate, and a successful reminder moves
    ``sent_at`` forward to open the next interval. Bounced, complained,
    declined and completed participants are suppressed (X-2).
    """
    now = now or timezone.now()
    enqueued = 0
    overdue = Participant.objects.filter(
        invitation_batch=None, completed_at__isnull=True, declined_at=None,
        sent_at__isnull=False, survey__status='active',
        survey__settings__reminders_enabled=True,
    ).exclude(delivery_status__in=('failed', 'bounced', 'complained')
              ).select_related('survey').order_by('pk')[:limit]
    for item in overdue:
        days = item.survey.settings.get('reminder_days', 7)
        if not isinstance(days, int) or days < 1:
            continue
        if item.sent_at >= now - timedelta(days=days):
            continue
        try:
            _, created = enqueue('email', f'reminder:{item.pk}:{item.sent_at.date().isoformat()}',
                                 {'participant_id': item.pk, 'provider': 'ad', 'step': 'reminder'},
                                 item.survey.tenant_id)
            if created:
                enqueued += 1
        except AlreadyDelivered:
            continue
    return enqueued
