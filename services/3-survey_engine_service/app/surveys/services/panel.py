"""Research panel selection and accounting. Call inside atomic requests."""
import secrets

from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import Participant
from app.surveys.panel_models import PanelMember, PanelInvitation, PanelPoints
from .invite_codes import token_digest


def attributes(value):
    if not isinstance(value, dict) or len(value) > 50 or any(
        not isinstance(s, str) or not s.strip() or len(s) > 100 or '\x00' in s
        for pair in value.items() for s in pair
    ):
        raise ValidationError('Provide up to 50 nonempty string attributes of at most 100 characters.')
    return value


def eligible(member):
    return bool(member.consented_at and not member.opted_out_at and not member.suspended)


def suspend_links(member):
    Participant.objects.filter(
        panelinvitation__member=member, completed_at=None, revoked_at=None,
    ).update(revoked_at=timezone.now(), token=None, token_digest=None, delivery_status='revoked')


def select_sample(survey, screen, field, quotas, preview):
    if survey.status != 'active' or not survey.published_revision:
        raise ValidationError('Publish this survey before sampling.')
    if survey.ends_at and survey.ends_at <= timezone.now():
        raise ValidationError('Survey closed.')
    attributes(screen)
    if field is not None and (not isinstance(field, str) or not field.strip() or len(field) > 100):
        raise ValidationError('Invalid stratum field.')
    if not isinstance(quotas, dict) or not quotas or len(quotas) > 100 or any(
        not isinstance(key, str) or not key.strip() or len(key) > 100 or '\x00' in key
        or type(n) is not int or n < 1 for key, n in quotas.items()
    ) or sum(quotas.values()) > 5000:
        raise ValidationError('Supply positive integer quotas for up to 100 strata, total at most 5000.')
    if field is None and set(quotas) != {'all'}:
        raise ValidationError('Use the all quota or specify a stratum field.')

    candidates = PanelMember.objects.filter(
        tenant_id=survey.tenant_id, suspended=False, opted_out_at=None, consented_at__isnull=False,
    ).order_by('pk')
    if not preview:
        candidates = candidates.select_for_update()
    excluded = {email.lower() for email in survey.participants.values_list('email', flat=True)}
    buckets = {name: [] for name in quotas}
    for member in candidates.iterator(chunk_size=500):
        if member.email in excluded or any(member.profile.get(k) != v for k, v in screen.items()):
            continue
        name = member.profile.get(field) if field else 'all'
        if name in buckets:
            buckets[name].append(member)
    counts = {k: len(v) for k, v in buckets.items()}
    if preview:
        return {'available': counts}
    if any(counts[k] < n for k, n in quotas.items()):
        raise ValidationError({'available': counts, 'detail': 'Insufficient eligible members.'})

    # Pair by email rather than relying on bulk_create returning generated IDs.
    chosen = [(name, member, secrets.token_urlsafe(32)) for name, quota in quotas.items()
              for member in secrets.SystemRandom().sample(buckets[name], quota)]
    Participant.objects.bulk_create([
        Participant(survey=survey, email=m.email, revision=survey.published_revision,
                    token_digest=token_digest(raw)) for _, m, raw in chosen
    ], batch_size=300)
    ids = dict(survey.participants.filter(campaign=None).values_list('email', 'pk'))
    PanelInvitation.objects.bulk_create([
        PanelInvitation(member=m, participant_id=ids[m.email], stratum=name)
        for name, m, _ in chosen
    ], batch_size=500)
    return {'invitations': [{'member_id': m.pk, 'participant_id': ids[m.email], 'token': raw}
                            for _, m, raw in chosen]}


def account(member, data):
    reason = data.get('reason')
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 255 or '\x00' in reason:
        raise ValidationError('A reason is required.')
    if 'reversal_of' in data:
        if 'amount' in data or 'invitation_id' in data:
            raise ValidationError('Reversals always offset the full original award.')
        original = get_object_or_404(member.ledger, pk=identifier(data['reversal_of']), amount__gt=0)
        if member.ledger.filter(reversal_of=original).exists():
            raise ValidationError('Already reversed.')
        return PanelPoints.objects.create(member=member, amount=-original.amount,
                                          reversal_of=original, reason=reason)
    amount = data.get('amount')
    if not eligible(member) or type(amount) is not int or not 1 <= amount <= 100000:
        raise ValidationError('An active member and positive integer award up to 100000 are required.')
    invite = get_object_or_404(member.invitations, pk=identifier(data.get('invitation_id')))
    if not invite.participant.completed_at or invite.participant.revoked_at:
        raise ValidationError('Valid completed participation required.')
    if member.ledger.filter(invitation=invite).exists():
        raise ValidationError('Already awarded.')
    return PanelPoints.objects.create(member=member, invitation=invite, amount=amount, reason=reason)


def identifier(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError('Invalid identifier.')
    return value


def details(member):
    return {
        'id': member.pk, 'email': member.email, 'profile': member.profile,
        'consent_version': member.consent_version, 'consented_at': member.consented_at,
        'opted_out_at': member.opted_out_at, 'suspended': member.suspended,
        'participations': member.invitations.filter(participant__completed_at__isnull=False).count(),
        'points': member.ledger.aggregate(total=Sum('amount'))['total'] or 0,
        'ledger': list(member.ledger.order_by('-id').values(
            'id', 'amount', 'invitation_id', 'reversal_of_id', 'reason', 'created_at')),
    }
