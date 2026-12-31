"""Expiring, single-use organization member invites (A1-4).

The raw invite code is returned exactly once at creation — or emailed when
the email backend is really configured, reusing the same configured backend
the distribution flow uses. Only its SHA-256 digest is stored. Acceptance is
public and answers expired, revoked, used and unknown codes with one generic
message so it never discloses whether an invite or account exists.
"""
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from app.surveys.models import AuditEvent, Membership, OrgInvite
from app.surveys.services.directory import capabilities
from app.surveys.services.invite_codes import token_digest
from .access import organization_member, require_org_permission

ROLES = ('admin', 'editor', 'viewer')
DEFAULT_EXPIRES_HOURS = 48
MAX_EXPIRES_HOURS = 168
INVALID_INVITE = 'This invite is invalid or no longer available.'


class AcceptInviteThrottle(AnonRateThrottle):
    scope = 'login'


def _invite_payload(invite):
    """Public invite fields; the raw code is never included."""
    return {
        'id': invite.pk,
        'email': invite.email,
        'role': invite.role,
        'created_at': invite.created_at.isoformat(),
        'expires_at': invite.expires_at.isoformat(),
        'accepted_at': invite.accepted_at.isoformat() if invite.accepted_at else None,
        'revoked_at': invite.revoked_at.isoformat() if invite.revoked_at else None,
    }


def _pending_query(tenant_id, email):
    return OrgInvite.objects.filter(
        tenant_id=tenant_id, email__iexact=email, accepted_at=None, revoked_at=None,
        expires_at__gt=timezone.now(),
    )


def _deliver_invite_email(invite, raw):
    """Email the invite code through the configured backend.

    Returns ``True`` only when the backend really accepted the message;
    there is never a fake "sent". A failure leaves the response as the
    only delivery (the code is still returned to the inviter).
    """
    if not capabilities(invite.tenant_id)['ad']['mail']:
        return False
    try:
        from django.conf import settings
        sent = send_mail(
            'Your organization invite',
            f'Use this invite code to join: {raw}\nIt expires at {invite.expires_at.isoformat()}.',
            settings.DEFAULT_FROM_EMAIL, [invite.email], fail_silently=False,
        )
    except Exception:
        return False
    return sent == 1


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_invites(request):
    """List invites (never the code) or create one; requires manage_members."""
    member = require_org_permission(request, 'manage_members')
    if request.method == 'GET':
        rows = OrgInvite.objects.filter(tenant_id=member.tenant_id).order_by('-pk')
        return Response([_invite_payload(row) for row in rows],
                        headers={'Cache-Control': 'private, no-store'})
    data = request.data if isinstance(request.data, dict) else None
    if data is None:
        raise ValidationError('Expected an object.')
    email = data.get('email')
    if not isinstance(email, str) or len(email) > 254:
        raise ValidationError({'email': 'Provide an email address.'})
    try:
        validate_email(email.strip())
    except DjangoValidationError:
        raise ValidationError({'email': 'Provide a valid email address.'})
    email = email.strip()
    role = data.get('role', 'editor')
    if role not in ROLES:
        raise ValidationError({'role': 'Role must be admin, editor or viewer.'})
    hours = data.get('expires_hours', DEFAULT_EXPIRES_HOURS)
    if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= MAX_EXPIRES_HOURS:
        raise ValidationError({'expires_hours': f'Choose an expiry between 1 and {MAX_EXPIRES_HOURS} hours.'})
    if _pending_query(member.tenant_id, email).exists():
        return Response({'detail': 'A pending invite already exists for this email.'}, status=409)
    raw = secrets.token_urlsafe(32)
    invite = OrgInvite.objects.create(
        tenant_id=member.tenant_id, email=email, role=role, code_digest=token_digest(raw),
        invited_by_id=str(request.user.pk),
        expires_at=timezone.now() + timedelta(hours=hours),
    )
    AuditEvent.objects.create(
        tenant_id=member.tenant_id, user=request.user, action='create.member_invite',
        object_id=str(invite.pk),
        detail={'model': 'orginvite', 'email': email, 'role': role,
                'expires_at': invite.expires_at.isoformat()},
    )
    emailed = _deliver_invite_email(invite, raw)
    # The raw code is returned exactly once; when email is not configured the
    # response is the only delivery.
    return Response({
        'invite_code': raw,
        'expires_at': invite.expires_at.isoformat(),
        'email': email,
        'role': role,
        'delivery': 'emailed' if emailed else 'returned',
    }, status=201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def member_invite_revoke(request):
    member = require_org_permission(request, 'manage_members')
    data = request.data if isinstance(request.data, dict) else None
    value = data.get('id') if isinstance(data, dict) else None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({'id': 'Provide the invite ID.'})
    invite = get_object_or_404(OrgInvite, pk=value, tenant_id=member.tenant_id)
    if invite.revoked_at is None:
        invite.revoked_at = timezone.now()
        invite.save(update_fields=['revoked_at'])
    AuditEvent.objects.create(
        tenant_id=member.tenant_id, user=request.user, action='revoke.member_invite',
        object_id=str(invite.pk), detail={'model': 'orginvite', 'email': invite.email},
    )
    return Response(_invite_payload(invite))


@api_view(['POST'])
@permission_classes([AllowAny])
@throttle_classes([AcceptInviteThrottle])
@transaction.atomic
def accept_invite(request):
    """Redeem an invite: create the account and membership, return a token.

    Expired, revoked, already-used and unknown codes all answer with the
    same generic message. An existing username is refused with the same
    generic message so the response never reveals whether the account
    exists.
    """
    data = request.data if isinstance(request.data, dict) else None
    code = data.get('invite_code') if isinstance(data, dict) else None
    username = data.get('username') if isinstance(data, dict) else None
    password = data.get('password') if isinstance(data, dict) else None
    if not all(isinstance(value, str) and value for value in (code, username, password)):
        raise ValidationError({'detail': INVALID_INVITE})
    invite = OrgInvite.objects.select_for_update().filter(code_digest=token_digest(code)).first()
    now = timezone.now()
    if invite is None or invite.revoked_at is not None or invite.accepted_at is not None \
            or invite.expires_at <= now:
        return Response({'detail': INVALID_INVITE}, status=400)
    User = get_user_model()
    if User.objects.filter(username=username).exists():
        return Response({'detail': INVALID_INVITE}, status=400)
    try:
        validate_password(password, User(username=username))
    except DjangoValidationError as exc:
        raise ValidationError({'password': exc.messages})
    user = User.objects.create_user(username=username, password=password)
    Membership.objects.create(user=user, tenant_id=invite.tenant_id, role=invite.role)
    OrgInvite.objects.filter(pk=invite.pk, accepted_at=None).update(accepted_by=user, accepted_at=now)
    token, _ = Token.objects.get_or_create(user=user)
    return Response({
        'token': token.key,
        'user': {'id': user.id, 'username': user.username},
        'tenants': list(user.survey_memberships.values('tenant_id', 'role')),
    })
