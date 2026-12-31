"""Response quotas with short-lived reservations (B-5).

A ``SurveyQuota`` bounds how many confirmed responses a survey accepts. The
last slot is handed out through a short-lived ``QuotaReservation`` created when
a response session starts and confirmed transactionally inside ``submit``.

Locking discipline: every mutation locks the ``SurveyQuota`` row with
``select_for_update()`` first. Surveys without a quota take no quota lock at
all, so quota bookkeeping never serializes quota-free surveys. Expired
reservations are swept on every quota check, so no separate expiry job is
needed.
"""
from datetime import timedelta

from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import QuotaReservation, SurveyQuota

CAPACITY_MESSAGE = "This survey has reached its response capacity."


def quota_for(survey):
    """The survey's quota row, or None when the survey is unbounded."""
    return SurveyQuota.objects.filter(survey=survey).first()


def lock_quota(survey):
    """Lock and return the survey's quota row, or None when there is no quota.

    Callers must already be inside a transaction; the row lock is held until
    commit so two concurrent last-slot submitters serialize on it.
    """
    return SurveyQuota.objects.select_for_update().filter(survey=survey).first()


def release_expired(quota, now=None):
    """Mark expired, unconfirmed holds as released. Returns the count freed."""
    now = now or timezone.now()
    return QuotaReservation.objects.filter(
        quota=quota, expires_at__lte=now,
        confirmed_at__isnull=True, released_at__isnull=True,
    ).update(released_at=now)


def _active(quota, now):
    return quota.reservations.filter(
        confirmed_at__isnull=True, released_at__isnull=True, expires_at__gt=now,
    )


def _sync_reserved(quota, now):
    """Keep the stored ``reserved`` counter equal to the active hold count."""
    active = _active(quota, now).count()
    if quota.reserved != active:
        quota.reserved = active
        quota.save(update_fields=["reserved", "updated_at"])


def _ensure_capacity(quota, now):
    if quota.completed + _active(quota, now).count() >= quota.limit:
        raise ValidationError({"quota": CAPACITY_MESSAGE})


def reserve_session_slot(quota, response_id, token=""):
    """Reserve one capacity slot for a response session (quota row locked).

    Idempotent: an existing active reservation for the same response_id is
    reused so a retried session request never takes a second slot. Raises
    ``ValidationError`` with a ``quota`` key when the survey is full.
    """
    now = timezone.now()
    release_expired(quota, now)
    existing = _active(quota, now).filter(response_id=response_id).first()
    if existing:
        _sync_reserved(quota, now)
        return existing
    _ensure_capacity(quota, now)
    reservation = QuotaReservation.objects.create(
        quota=quota, response_id=response_id, token=token or "",
        expires_at=now + timedelta(seconds=quota.reservation_ttl_seconds),
    )
    quota.reserved = _active(quota, now).count()
    quota.save(update_fields=["reserved", "updated_at"])
    return reservation


def check_submit_capacity(quota, response_id):
    """Capacity gate for ``submit`` (quota row locked, before the insert).

    A respondent holding an active reservation for this response_id has
    already been counted against the limit and passes without a re-check.
    """
    now = timezone.now()
    release_expired(quota, now)
    if not _active(quota, now).filter(response_id=response_id).exists():
        _ensure_capacity(quota, now)


def confirm_submit_slot(quota, response_id):
    """Confirm the reservation and count the response (quota row locked).

    Called after the submission row exists, inside the same transaction, so a
    failed insert can never consume a slot. Respondents who skipped the
    session flow get a reservation created directly in the confirmed state.
    """
    now = timezone.now()
    reservation = quota.reservations.filter(response_id=response_id).order_by("-created_at").first()
    if reservation is None:
        QuotaReservation.objects.create(
            quota=quota, response_id=response_id,
            expires_at=now + timedelta(seconds=quota.reservation_ttl_seconds),
            confirmed_at=now,
        )
    else:
        reservation.confirmed_at = now
        reservation.released_at = None
        reservation.expires_at = now + timedelta(seconds=quota.reservation_ttl_seconds)
        reservation.save(update_fields=["confirmed_at", "released_at", "expires_at"])
    quota.completed += 1
    quota.reserved = _active(quota, now).count()
    quota.save(update_fields=["completed", "reserved", "updated_at"])
