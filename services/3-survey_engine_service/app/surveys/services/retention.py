"""Organization-scoped data retention (X-14).

Each tenant has at most one ``RetentionRule`` naming the data kinds it covers
and how long they are kept. ``purge_expired`` deletes or anonymizes rows older
than the cut-off (``now - keep_days``) and never touches newer data.

Scope notes:
- ``answers`` alone means anonymization: answer bodies (``answer_text`` and
  ``answer_value``) of old submissions are blanked while the submission row
  itself is kept. When ``submissions`` is also listed the old submissions are
  deleted outright (answers cascade), so the anonymization pass is skipped.
- Participant identity (``Participant`` rows, emails, tokens) is NOT deleted
  by these rules; identity erasure is a separate, explicit process.
- ``DeliveryEvent`` rows are not tenant-scoped; only rows whose ``detail``
  JSON carries the rule's ``tenant_id`` are purged. Rows without it are kept.
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import (
    Answer, AuditEvent, DeliveryEvent, ResponseSession, RetentionRule,
    Submission,
)

KINDS = ('submissions', 'answers', 'response_sessions', 'audit_events', 'delivery_events')


def validate_rule(data):
    """Return (applies_to, keep_days) for a retention payload or raise."""
    if not isinstance(data, dict):
        raise ValidationError('Expected an object.')
    applies_to = data.get('applies_to')
    if not isinstance(applies_to, list) or not applies_to:
        raise ValidationError({'applies_to': 'Choose at least one data kind.'})
    if any(not isinstance(kind, str) for kind in applies_to) or len(set(applies_to)) != len(applies_to):
        raise ValidationError({'applies_to': 'Data kinds must be unique strings.'})
    unknown = set(applies_to) - set(KINDS)
    if unknown:
        raise ValidationError({'applies_to': f'Unknown data kinds: {sorted(unknown)}.'})
    keep_days = data.get('keep_days')
    if isinstance(keep_days, bool) or not isinstance(keep_days, int) or not 1 <= keep_days <= 3650:
        raise ValidationError({'keep_days': 'keep_days must be an integer from 1 to 3650.'})
    return sorted(set(applies_to)), keep_days


def purge_expired(dry_run=False, now=None):
    """Apply every tenant's retention rule; return per-kind counts.

    With ``dry_run`` the same rows are counted but nothing is deleted or
    updated. Counts are aggregated across rules per data kind.
    """
    now = now or timezone.now()
    counts = {}

    def record(kind, number):
        if number:
            counts[kind] = counts.get(kind, 0) + number

    for rule in RetentionRule.objects.all():
        cutoff = now - timedelta(days=rule.keep_days)
        kinds = set(rule.applies_to or [])
        tenant = rule.tenant_id
        if 'response_sessions' in kinds:
            qs = ResponseSession.objects.filter(survey__tenant_id=tenant, updated_at__lt=cutoff)
            record('response_sessions', _delete(qs, dry_run))
        if 'submissions' in kinds:
            qs = Submission.objects.filter(survey__tenant_id=tenant, submitted_at__lt=cutoff)
            # Count before deleting: the collector's total would include cascaded rows.
            record('submissions', _delete(qs, dry_run))
        elif 'answers' in kinds:
            qs = Answer.objects.filter(
                submission__survey__tenant_id=tenant,
                submission__submitted_at__lt=cutoff,
            ).exclude(answer_text='', answer_value={})
            if not dry_run:
                from ..models import ResponseUpload
                ResponseUpload.objects.filter(
                    submission__survey__tenant_id=tenant, submission__submitted_at__lt=cutoff,
                ).delete()
            record('answers', qs.count() if dry_run else qs.update(answer_text='', answer_value={}))
        if 'audit_events' in kinds:
            qs = AuditEvent.objects.filter(tenant_id=tenant, created_at__lt=cutoff)
            record('audit_events', _delete(qs, dry_run))
        if 'delivery_events' in kinds:
            qs = DeliveryEvent.objects.filter(detail__tenant_id=tenant, created_at__lt=cutoff)
            record('delivery_events', _delete(qs, dry_run))
    return counts


def _delete(qs, dry_run):
    count = qs.count()
    if not dry_run:
        qs.delete()
    return count
