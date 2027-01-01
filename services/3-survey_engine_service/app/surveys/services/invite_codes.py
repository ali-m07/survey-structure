"""Personal invitation links and organization invite codes as secrets (A3-3, A1-4).

Raw tokens are issued exactly once at generation/rotation time and only their
SHA-256 digest is stored. Historical rows keep their legacy raw ``token``
until rotated; a follow-up migration can null them once no code reads it.
No function here may log or persist a raw token.
"""
import hashlib
import secrets

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from app.surveys.models import Participant


def token_digest(raw):
    """SHA-256 hex digest of a raw token or invite code."""
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_participant_token(participant):
    """Rotate a participant's personal link and return the raw token once.

    Stores only the digest of a freshly generated token, clears the legacy
    raw ``token`` and clears ``revoked_at`` so a rotated invitation becomes
    usable again. In-progress respondents are protected by the caller.
    """
    if participant.revoked_at and hasattr(participant, 'panelinvitation'):
        raise ValidationError('Revoked panel invitations cannot be reissued.')
    raw = secrets.token_urlsafe(32)
    participant.token = None
    participant.token_digest = token_digest(raw)
    participant.revoked_at = None
    participant.revision = participant.survey.published_revision
    participant.save(update_fields=['token', 'token_digest', 'revoked_at', 'revision'])
    return raw


def participant_for_token(survey, raw):
    """Resolve the participant for one raw token, or None.

    New rows store only ``token_digest``; historical rows still resolve by
    their legacy raw ``token`` until rotated. Both paths are tried on every
    lookup so rotation is gradual.
    """
    if not isinstance(raw, str) or not raw:
        return None
    if len(raw) > 255:
        return None
    participant = survey.participants.filter(token_digest=token_digest(raw)).first()
    if participant is None:
        participant = survey.participants.filter(token=raw).first()
    return participant


@transaction.atomic
def rotate_participant(participant):
    """Issue a fresh personal link, refusing in-progress respondents.

    Rotating a participant who already ``started_at`` would break their
    in-flight response, so it is refused with a 400. The rotation is
    guarded by a conditional update on ``started_at`` so a concurrent
    ``record_open`` cannot slip through between the check and the write.
    Returns the raw token exactly once.
    """
    participant = Participant.objects.select_for_update().select_related('survey').get(pk=participant.pk)
    if participant.started_at is not None:
        raise ValidationError('This invitation was already opened; it cannot be rotated.')
    return issue_participant_token(participant)


def participant_link(survey_id, raw_token, web_origin):
    from urllib.parse import urlencode
    return f"{web_origin}/survey/{survey_id}?{urlencode({'token': raw_token})}"


def invite_code_digest(raw):
    """SHA-256 hex digest of a raw organization invite code (A1-4)."""
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_invite_code():
    """Generate a raw single-use invite code; only its digest is stored."""
    raw = secrets.token_urlsafe(32)
    return raw, token_digest(raw)


def invite_is_open(invite, now=None):
    """Whether an invite may still be accepted (not expired/revoked/used)."""
    now = now or timezone.now()
    return (invite.accepted_at is None and invite.revoked_at is None
            and invite.expires_at > now)
