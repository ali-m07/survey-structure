"""Research panel service (X-11): consent, screening, sampling, points, fraud.

Contracts:

* Consent is versioned and required: ``grant_consent`` writes
  ``{version, purpose, granted_at, revoked_at: null}``; ``revoke_consent``
  sets ``revoked_at`` and moves the member to ``opted_out``. An invitation
  is only enqueued for a member with a live grant and ``active`` status.
* The points ledger is append-only. ``balance_after`` is stored but always
  computed inside the award transaction under a lock on the member row, so
  concurrent awards serialize; the balance read is the last entry's
  ``balance_after`` (0 with no entries). Reversals are compensating entries
  — the original row is never mutated.
* Fraud flags are review-only: a duplicate participation attempt raises an
  open ``PanelFraudFlag`` for an administrator and never auto-suspends the
  member.
"""
import random
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import (
    PanelContactCap, PanelFraudFlag, PanelInvitationLog, PanelMember,
    PanelPointsLedger, PanelSampleDraw, PanelSegment,
)
from app.surveys.services.delivery_outbox import enqueue

# Monthly contact cap per member (module constant; per-segment overrides are
# deliberately not implemented in this slice).
MONTHLY_CONTACT_CAP = 4
# Maximum free-form demographic keys/values on a member profile.
PROFILE_MAX_KEYS = 20
PROFILE_MAX_VALUE_CHARS = 200
SEGMENT_OPS = ('eq', 'in', 'gte', 'lte')


def validate_profile(profile):
    """Bound a member profile: a dict of at most 20 keys, values ≤200 chars."""
    if profile in (None, ''):
        return {}
    if not isinstance(profile, dict):
        raise ValidationError({'profile': 'Provide an object of profile keys.'})
    if len(profile) > PROFILE_MAX_KEYS:
        raise ValidationError({'profile': f'At most {PROFILE_MAX_KEYS} profile keys.'})
    for key, value in profile.items():
        if not isinstance(key, str) or not key.strip() or len(key) > 100:
            raise ValidationError({'profile': {key: 'Profile keys must be non-empty strings.'}})
        if isinstance(value, (dict, list)) or (isinstance(value, str) and len(value) > PROFILE_MAX_VALUE_CHARS):
            raise ValidationError({'profile': {key: f'Values must be scalars of at most {PROFILE_MAX_VALUE_CHARS} characters.'}})
    return dict(profile)


def validate_rules(rules):
    """Validate a segment rule list: ``{key, op, values}`` over profile keys."""
    if rules in (None, ''):
        return []
    if not isinstance(rules, list):
        raise ValidationError({'rules': 'Provide a list of rules.'})
    if len(rules) > 50:
        raise ValidationError({'rules': 'At most 50 rules per segment.'})
    cleaned = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValidationError({'rules': 'Each rule must be an object.'})
        key, op, values = rule.get('key'), rule.get('op'), rule.get('values')
        if not isinstance(key, str) or not key.strip() or len(key) > 100:
            raise ValidationError({'rules': {'key': 'Rule keys must be non-empty strings.'}})
        if op not in SEGMENT_OPS:
            raise ValidationError({'rules': {'op': f'Use one of {", ".join(SEGMENT_OPS)}.'}})
        if not isinstance(values, list) or not values or len(values) > 50:
            raise ValidationError({'rules': {'values': 'Provide 1 to 50 values.'}})
        cleaned.append({'key': key.strip(), 'op': op, 'values': values})
    return cleaned


def _number(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def screen(member, rules):
    """Evaluate segment ``rules`` against a member profile.

    Missing profile keys fail their rule. ``eq`` compares against the first
    value, ``in`` against the value set, ``gte``/``lte`` compare numerically
    against the first value. Returns an eligibility bool.
    """
    for rule in rules:
        if rule['key'] not in member.profile:
            return False
        value = member.profile[rule['key']]
        op, values = rule['op'], rule['values']
        if op == 'eq':
            if str(value) != str(values[0]):
                return False
        elif op == 'in':
            if str(value) not in {str(item) for item in values}:
                return False
        else:
            number = _number(value)
            bound = _number(values[0])
            if number is None or bound is None:
                return False
            if op == 'gte' and number < bound:
                return False
            if op == 'lte' and number > bound:
                return False
    return True


def grant_consent(member, version, purpose):
    """Record a live consent grant (versioned); re-granting revives an opted-out member."""
    if not isinstance(version, str) or not version.strip() or len(version) > 50:
        raise ValidationError({'version': 'Provide a consent version of up to 50 characters.'})
    if not isinstance(purpose, str) or not purpose.strip() or len(purpose) > 200:
        raise ValidationError({'purpose': 'Provide a purpose of up to 200 characters.'})
    member.consent = {
        'version': version.strip(), 'purpose': purpose.strip(),
        'granted_at': timezone.now().isoformat(), 'revoked_at': None,
    }
    if member.status == 'opted_out':
        member.status = 'active'
    member.save(update_fields=['consent', 'status', 'updated_at'])
    return member.consent


def revoke_consent(member, reason=''):
    """Revoke consent and opt the member out; future sends are refused."""
    consent = dict(member.consent or {})
    consent['revoked_at'] = timezone.now().isoformat()
    if isinstance(reason, str) and reason.strip():
        consent['reason'] = reason.strip()[:200]
    member.consent = consent
    member.status = 'opted_out'
    member.save(update_fields=['consent', 'status', 'updated_at'])
    return member.consent


def has_live_consent(member):
    consent = member.consent or {}
    return bool(consent.get('granted_at')) and consent.get('revoked_at') is None


def can_send(member):
    """A member is sendable only when active with a live consent grant."""
    return member.status == 'active' and has_live_consent(member)


def _month_start(today=None):
    return (today or timezone.localdate()).replace(day=1)


@transaction.atomic
def stratified_sample(segments, per_segment_count, seed, reason=''):
    """Deterministic stratified draw over the given segments.

    Only active, consented members that pass the segment rules are
    candidates. ``random.Random(seed)`` shuffles the pk-ordered candidate
    list, so the same seed always draws the same members. Each draw is
    recorded as a ``PanelSampleDraw`` row. A segment with fewer eligible
    members than requested is reported in ``shortfall`` (a warning, never
    an exception).
    """
    if isinstance(per_segment_count, bool) or not isinstance(per_segment_count, int) or per_segment_count < 1:
        raise ValidationError({'per_segment_count': 'Provide a positive integer.'})
    if per_segment_count > 10000:
        raise ValidationError({'per_segment_count': 'At most 10000 members per segment.'})
    if not isinstance(seed, str) or not seed.strip() or len(seed) > 64:
        raise ValidationError({'seed': 'Provide a seed of up to 64 characters.'})
    if reason and (not isinstance(reason, str) or len(reason) > 200):
        raise ValidationError({'reason': 'Provide a reason of up to 200 characters.'})
    rng = random.Random(seed)
    draws, shortfall = [], {}
    for segment in segments:
        candidates = [m for m in PanelMember.objects.filter(
            tenant_id=segment.tenant_id, status='active',
        ).order_by('id') if has_live_consent(m) and screen(m, segment.rules)]
        rng.shuffle(candidates)
        drawn = candidates[:per_segment_count]
        if len(drawn) < per_segment_count:
            shortfall[str(segment.pk)] = per_segment_count - len(drawn)
        PanelSampleDraw.objects.create(
            tenant_id=segment.tenant_id, seed=seed, segment=segment,
            member_ids=[m.pk for m in drawn], reason=reason or '',
        )
        draws.append({
            'segment': segment.pk, 'segment_name': segment.name,
            'member_ids': [m.pk for m in drawn],
            'requested': per_segment_count, 'drawn': len(drawn),
        })
    return {'draws': draws, 'shortfall': shortfall, 'seed': seed}


def member_balance(member):
    """Current points balance: the stored ``balance_after`` of the last entry."""
    last = member.ledger.order_by('-created_at', '-id').first()
    return last.balance_after if last else Decimal('0.00')


@transaction.atomic
def award_points(member, entry_key, delta, kind='award', reference=''):
    """Idempotent ledger append; returns ``(entry, created)``.

    The member row lock serializes concurrent awards, so the stored
    ``balance_after`` is always the true running total. A retry with the
    same ``entry_key`` returns the existing entry without a second credit.
    """
    if not isinstance(entry_key, str) or not entry_key.strip() or len(entry_key) > 100:
        raise ValidationError({'entry_key': 'Provide an idempotency key of up to 100 characters.'})
    if kind not in dict(PanelPointsLedger.KIND_CHOICES):
        raise ValidationError({'kind': 'Unknown ledger kind.'})
    if isinstance(delta, bool):
        raise ValidationError({'delta': 'Provide a number.'})
    try:
        delta = Decimal(str(delta)).quantize(Decimal('0.01'))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({'delta': 'Provide a number.'})
    if not delta.is_finite() or abs(delta) > Decimal('999999.99'):
        raise ValidationError({'delta': 'Provide a number up to 999999.99 in magnitude.'})
    locked = PanelMember.objects.select_for_update().get(pk=member.pk)
    existing = locked.ledger.filter(entry_key=entry_key).first()
    if existing is not None:
        return existing, False
    balance = member_balance(locked) + delta
    entry = PanelPointsLedger.objects.create(
        member=locked, entry_key=entry_key, delta=delta, balance_after=balance,
        kind=kind, reference=str(reference or '')[:200],
    )
    return entry, True


def reversal_key(entry_key):
    return f'reverse:{entry_key}'[:100]


@transaction.atomic
def reverse_points(entry_key, reason=''):
    """Compensate one ledger entry exactly once; returns ``(entry, created)``.

    The reversal is a new ``reversal`` entry with the negated delta; the
    original row is never mutated. Reversing twice returns the existing
    compensating entry.
    """
    if not isinstance(entry_key, str) or not entry_key.strip():
        raise ValidationError({'entry_key': 'Provide the original entry key.'})
    original = PanelPointsLedger.objects.filter(entry_key=entry_key).select_related('member').first()
    if original is None:
        raise ValidationError({'entry_key': 'Unknown ledger entry.'})
    key = reversal_key(entry_key)
    existing = PanelPointsLedger.objects.filter(entry_key=key).first()
    if existing is not None:
        return existing, False
    entry, _created = award_points(
        original.member, key, -original.delta, kind='reversal',
        reference=original.reference,
    )
    entry.note = str(reason or '')[:500]
    entry.save(update_fields=['note'])
    return entry, True


def _duplicate_attempt(member, survey, campaign):
    """A second invitation for the same member+survey is a review flag, never a suspension."""
    if survey is None:
        return False
    previous = PanelInvitationLog.objects.filter(member=member, survey=survey).exclude(
        campaign=campaign).exists()
    return previous


@transaction.atomic
def send_invitation(member, survey=None, campaign='', kind='invitation'):
    """Consent-gated, capped, fraud-checked invitation enqueue.

    Refuses (ValidationError) when the member is not active, has no live
    consent grant, or already reached the monthly contact cap. Duplicate
    participation attempts raise an open fraud flag for review without
    blocking the send or suspending the member. The outbox row is enqueued
    in the same transaction as the log and cap increment, reusing the
    delivery outbox ``email`` channel.
    """
    if kind not in dict(PanelInvitationLog.KIND_CHOICES):
        raise ValidationError({'kind': 'Unknown invitation kind.'})
    if campaign and (not isinstance(campaign, str) or len(campaign) > 100):
        raise ValidationError({'campaign': 'Provide a campaign name of up to 100 characters.'})
    locked = PanelMember.objects.select_for_update().get(pk=member.pk)
    if locked.status != 'active':
        raise ValidationError({'member': 'This member is not active; sends are refused.'})
    if not has_live_consent(locked):
        raise ValidationError({'consent': 'Consent must be granted before an invitation is sent.'})
    if _duplicate_attempt(locked, survey, campaign or ''):
        existing = PanelFraudFlag.objects.filter(
            member=locked, status='open', reason='duplicate_participation',
        ).exists()
        if not existing:
            PanelFraudFlag.objects.create(
                member=locked, reason='duplicate_participation',
                detail={'survey': survey.pk if survey else None,
                        'campaigns': sorted({campaign or '', _last_campaign(locked, survey) or ''})},
            )
    period = _month_start()
    cap, _created = PanelContactCap.objects.select_for_update().get_or_create(
        member=locked, period_start=period)
    if cap.count >= MONTHLY_CONTACT_CAP:
        raise ValidationError(
            {'contact_cap': f'Monthly contact cap of {MONTHLY_CONTACT_CAP} already reached.'})
    cap.count = F('count') + 1
    cap.save(update_fields=['count'])
    log = PanelInvitationLog.objects.create(
        member=locked, survey=survey, campaign=campaign or '', kind=kind)
    enqueue('email', f'panel:{locked.pk}:{kind}:{log.pk}',
            {'member_id': locked.pk, 'email': locked.email, 'kind': kind,
             'survey_id': survey.pk if survey else None, 'campaign': campaign or ''},
            locked.tenant_id)
    return log


def _last_campaign(member, survey):
    log = PanelInvitationLog.objects.filter(member=member, survey=survey).order_by('-id').first()
    return log.campaign if log else ''


def resolve_fraud_flag(flag):
    """Mark an open flag reviewed (idempotent)."""
    if flag.status != 'reviewed':
        flag.status = 'reviewed'
        flag.save(update_fields=['status'])
    return flag


def month_period(today=None):
    """The (period_start, period_end) of the current contact-cap month."""
    start = _month_start(today)
    if start.month == 12:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year, start.month + 1, 1)
    return start, end
