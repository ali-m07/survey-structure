import hashlib
import hmac
import ipaddress
import json
import os
import random
import re
import socket
import uuid
from datetime import timedelta
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import WebhookDelivery

RETRY_BASE_SECONDS = 30
RETRY_CAP_SECONDS = 3600
RETRY_JITTER_SECONDS = 10
SIGNATURE_VERSION = 'v1'
TERMINAL_CLIENT_STATUSES = range(400, 500)
RETRYABLE_CLIENT_STATUSES = (408, 429)


def _setting(name, default):
    return getattr(settings, name, default)


def _timeout():
    try:
        return int(_setting('WEBHOOK_TIMEOUT', 8))
    except (TypeError, ValueError):
        return 8


def _private_host_allowlist():
    raw = _setting('WEBHOOK_ALLOW_PRIVATE_HOSTS', '') or os.environ.get('WEBHOOK_ALLOW_PRIVATE_HOSTS', '')
    if isinstance(raw, (list, tuple, set)):
        return {str(item).strip().lower() for item in raw if str(item).strip()}
    return {item.strip().lower() for item in str(raw).split(',') if item.strip()}


def _is_loopback(hostname):
    return hostname.lower() in ('localhost', '127.0.0.1', '::1')


def validate_url(url):
    """Require a public HTTPS endpoint. DEBUG allows local http for development."""
    try:
        if not isinstance(url, str) or not url:
            raise ValueError()
        parsed = urlparse(url)
        hostname = parsed.hostname
        if not hostname or parsed.username or parsed.password:
            raise ValueError()
        allowlist = _private_host_allowlist()
        host_allowlisted = hostname.lower() in allowlist
        debug_local = bool(_setting('DEBUG', False)) and _is_loopback(hostname)
        if parsed.scheme == 'http':
            if not (debug_local or host_allowlisted):
                raise ValueError()
        elif parsed.scheme != 'https':
            raise ValueError()
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        addresses = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        if not addresses:
            raise ValueError()
        for item in addresses:
            address = ipaddress.ip_address(item[4][0].split('%')[0])
            if str(address) in allowlist or host_allowlisted:
                continue
            if debug_local and address.is_loopback:
                continue
            if not address.is_global:
                raise ValueError()
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('Webhook requires a reachable public HTTPS URL.')
    return url


def redact(text, secret=None):
    """Remove secrets and URL query tokens before persisting error text."""
    value = str(text or '')
    if secret:
        value = value.replace(secret, '••••')
    value = re.sub(r'(https?://[^\s?\'"#]+)\?[^\s\'"#]*', r'\1?[redacted]', value)
    value = re.sub(
        r'(?i)\b(token|secret|key|signature|password|api_key)=([^\s&\'"]+)',
        r'\1=[redacted]', value,
    )
    return value[:2000]


def _signature(secret, timestamp, body):
    signed = timestamp.encode('utf-8') + b'.' + body
    return hmac.new(secret.encode('utf-8'), signed, hashlib.sha256).hexdigest()


def _payload(delivery, event_id):
    submission = delivery.submission
    return json.dumps({
        'event': delivery.event_type,
        'event_id': str(event_id),
        'delivery_id': delivery.id,
        'payload_version': delivery.payload_version,
        'survey_id': submission.survey_id,
        'submission_id': delivery.submission_id,
        'answers': list(submission.answers.values('question_id', 'answer_value')),
    }, ensure_ascii=False).encode('utf-8')


def _headers(secret, event_id, timestamp, body):
    signature = _signature(secret, timestamp, body)
    return {
        'Content-Type': 'application/json',
        'X-Survey-Signature': signature,
        'X-Porsnama-Event-Id': str(event_id),
        'X-Porsnama-Timestamp': timestamp,
        'X-Porsnama-Signature-Version': SIGNATURE_VERSION,
    }


def backoff_delay(attempts, random_fn=None):
    """Exponential backoff with jitter: min(base * 2**(attempts-1), cap) + jitter."""
    random_fn = random_fn or random.uniform
    exponent = max(int(attempts) - 1, 0)
    delay = min(RETRY_BASE_SECONDS * (2 ** exponent), RETRY_CAP_SECONDS)
    jitter = random_fn(0, RETRY_JITTER_SECONDS)
    return delay + jitter


def _event_id_for(delivery):
    if delivery.event_id:
        return delivery.event_id
    submission = delivery.submission
    event_id = submission.response_id or uuid.uuid4()
    delivery.event_id = event_id
    return event_id


def _mark_success(delivery, hook, response_status, now):
    delivery.status = 'delivered'
    delivery.response_status = response_status
    delivery.error = ''
    delivery.last_error = ''
    delivery.delivered_at = now
    delivery.next_attempt_at = None
    hook.last_success_at = now
    hook.failure_count = 0
    hook.save(update_fields=['last_success_at', 'failure_count'])


def _mark_terminal_failure(delivery, hook, message, response_status, now):
    delivery.status = 'failed'
    delivery.response_status = response_status
    delivery.last_error = message
    delivery.error = message
    delivery.next_attempt_at = None
    delivery.delivered_at = None
    hook.failure_count = F('failure_count') + 1
    hook.save(update_fields=['failure_count'])
    hook.refresh_from_db(fields=['failure_count'])


def _mark_retryable_failure(delivery, hook, message, response_status, now, random_fn=None):
    delivery.response_status = response_status
    delivery.last_error = message
    delivery.error = message
    delivery.delivered_at = None
    if delivery.attempts >= delivery.max_attempts:
        delivery.status = 'dead'
        delivery.next_attempt_at = None
    else:
        delivery.status = 'failed'
        delay = backoff_delay(delivery.attempts, random_fn)
        delivery.next_attempt_at = now + timedelta(seconds=delay)
    hook.failure_count = F('failure_count') + 1
    hook.save(update_fields=['failure_count'])
    hook.refresh_from_db(fields=['failure_count'])


def deliver(delivery, random_fn=None, now=None):
    """Send one delivery attempt and persist the real outcome.

    Called directly on a pending/failed row it increments attempts itself; called
    on a row already claimed by claim_deliveries (status='sending') it uses the
    attempts counter incremented by the claim.
    """
    now = now or timezone.now()
    hook = delivery.webhook
    if delivery.status != 'sending':
        delivery.attempts += 1
        delivery.last_attempt_at = now
    event_id = _event_id_for(delivery)
    try:
        validate_url(hook.url)
    except ValidationError:
        message = 'Webhook URL is not a public HTTPS endpoint; delivery blocked.'
        delivery.status = 'dead'
        delivery.last_error = message
        delivery.error = message
        delivery.next_attempt_at = None
        delivery.delivered_at = None
        hook.failure_count = F('failure_count') + 1
        hook.save(update_fields=['failure_count'])
        hook.refresh_from_db(fields=['failure_count'])
        delivery.save(update_fields=['attempts', 'last_attempt_at', 'status', 'last_error', 'error', 'next_attempt_at', 'delivered_at', 'event_id'])
        return delivery
    body = _payload(delivery, event_id)
    timestamp = str(int(now.timestamp()))
    headers = _headers(hook.secret, event_id, timestamp, body)
    try:
        response = requests.post(
            hook.url, data=body, headers=headers, timeout=_timeout(), allow_redirects=False,
        )
        status_code = response.status_code
    except requests.Timeout as exc:
        message = redact(f'Request timed out after {_timeout()}s: {type(exc).__name__}', hook.secret)
        _mark_retryable_failure(delivery, hook, message, None, now, random_fn)
        delivery.save(update_fields=['attempts', 'last_attempt_at', 'status', 'response_status', 'last_error', 'error', 'next_attempt_at', 'delivered_at', 'event_id'])
        return delivery
    except Exception as exc:
        message = redact(f'Network error: {type(exc).__name__}: {exc}', hook.secret)
        _mark_retryable_failure(delivery, hook, message, None, now, random_fn)
        delivery.save(update_fields=['attempts', 'last_attempt_at', 'status', 'response_status', 'last_error', 'error', 'next_attempt_at', 'delivered_at', 'event_id'])
        return delivery
    if 200 <= status_code < 300:
        _mark_success(delivery, hook, status_code, now)
    elif status_code in TERMINAL_CLIENT_STATUSES and status_code not in RETRYABLE_CLIENT_STATUSES:
        message = redact(f'Endpoint rejected the event with HTTP {status_code}.', hook.secret)
        _mark_terminal_failure(delivery, hook, message, status_code, now)
    else:
        message = redact(f'Endpoint returned HTTP {status_code}.', hook.secret)
        _mark_retryable_failure(delivery, hook, message, status_code, now, random_fn)
    delivery.save(update_fields=[
        'attempts', 'last_attempt_at', 'status', 'response_status', 'last_error', 'error',
        'next_attempt_at', 'delivered_at', 'event_id',
    ])
    return delivery


def claim_deliveries(limit=100, now=None, webhook=None):
    """Atomically claim due deliveries for sending.

    Uses SELECT ... FOR UPDATE SKIP LOCKED when the database supports it and a
    conditional status update as the authoritative claim, so two concurrent
    workers cannot claim the same attempt.
    """
    now = now or timezone.now()
    due = WebhookDelivery.objects.filter(
        webhook__enabled=True,
        status__in=('pending', 'failed'),
        attempts__lt=F('max_attempts'),
        next_attempt_at__lte=now,
    )
    if webhook is not None:
        due = due.filter(webhook=webhook)
    due = due.order_by('next_attempt_at', 'id')
    claimed_ids = []
    if connection.features.has_select_for_update_skip_locked:
        with transaction.atomic():
            candidates = list(due.select_for_update(skip_locked=True).values_list('pk', flat=True)[:limit])
            for pk in candidates:
                updated = WebhookDelivery.objects.filter(
                    pk=pk, status__in=('pending', 'failed'), attempts__lt=F('max_attempts'),
                    next_attempt_at__lte=now,
                ).update(status='sending', attempts=F('attempts') + 1, last_attempt_at=now)
                if updated:
                    claimed_ids.append(pk)
    else:
        candidates = list(due.values_list('pk', flat=True)[:limit])
        for pk in candidates:
            with transaction.atomic():
                updated = WebhookDelivery.objects.filter(
                    pk=pk, status__in=('pending', 'failed'), attempts__lt=F('max_attempts'),
                    next_attempt_at__lte=now,
                ).update(status='sending', attempts=F('attempts') + 1, last_attempt_at=now)
                if updated:
                    claimed_ids.append(pk)
    return list(WebhookDelivery.objects.filter(pk__in=claimed_ids).select_related('webhook', 'submission').order_by('next_attempt_at', 'id'))


def process_due(limit=100, now=None, random_fn=None, webhook=None):
    """Claim due deliveries and deliver each claimed attempt once."""
    claimed = claim_deliveries(limit=limit, now=now, webhook=webhook)
    return [deliver(delivery, random_fn=random_fn, now=now) for delivery in claimed]


def enqueue(submission):
    now = timezone.now()
    event_id = submission.response_id or uuid.uuid4()
    for hook in submission.survey.webhooks.filter(enabled=True, disabled_at__isnull=True):
        if hook.event_types and 'response.completed' not in hook.event_types:
            continue
        delivery, created = WebhookDelivery.objects.get_or_create(
            webhook=hook, submission=submission,
            defaults={
                'event_id': event_id,
                'event_type': 'response.completed',
                'status': 'pending',
                'next_attempt_at': now,
            },
        )
        if not created and delivery.event_id is None:
            delivery.event_id = event_id
            delivery.save(update_fields=['event_id'])


def send_test_event(webhook, now=None):
    """Send a signed webhook.test event synchronously and report the real outcome."""
    now = now or timezone.now()
    event_id = uuid.uuid4()
    timestamp = str(int(now.timestamp()))
    body = json.dumps({
        'event': 'webhook.test',
        'event_id': str(event_id),
        'delivery_id': None,
        'payload_version': 'v1',
        'survey_id': webhook.survey_id,
        'message': 'This is a test event from Porsnama webhooks.',
    }, ensure_ascii=False).encode('utf-8')
    headers = _headers(webhook.secret, event_id, timestamp, body)
    try:
        validate_url(webhook.url)
    except ValidationError:
        return {
            'status': 'failed',
            'response_status': None,
            'error': 'Webhook URL is not a public HTTPS endpoint.',
            'event_id': str(event_id),
        }
    try:
        response = requests.post(
            webhook.url, data=body, headers=headers, timeout=_timeout(), allow_redirects=False,
        )
    except requests.Timeout as exc:
        return {
            'status': 'failed',
            'response_status': None,
            'error': redact(f'Request timed out after {_timeout()}s: {type(exc).__name__}', webhook.secret),
            'event_id': str(event_id),
        }
    except Exception as exc:
        return {
            'status': 'failed',
            'response_status': None,
            'error': redact(f'Network error: {type(exc).__name__}: {exc}', webhook.secret),
            'event_id': str(event_id),
        }
    if 200 <= response.status_code < 300:
        return {
            'status': 'delivered',
            'response_status': response.status_code,
            'error': '',
            'event_id': str(event_id),
        }
    return {
        'status': 'failed',
        'response_status': response.status_code,
        'error': redact(f'Endpoint returned HTTP {response.status_code}.', webhook.secret),
        'event_id': str(event_id),
    }
