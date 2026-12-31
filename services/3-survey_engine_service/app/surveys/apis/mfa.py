from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AdminMFA, AuditEvent
from .access import organization_member
from ..services import mfa as mfa_service


def otpauth_url(secret, username):
    label = quote(f'Porsnama:{username}', safe=':')
    return f'otpauth://totp/{label}?secret={secret}&issuer=Porsnama'


def _payload(mfa):
    return {
        'confirmed': mfa.confirmed_at is not None,
        'recovery_codes_remaining': len(mfa.recovery_codes or []),
        'last_used_at': mfa.last_used_at.isoformat() if mfa.last_used_at else None,
    }


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def mfa_enroll(request):
    """Start enrollment: store an unconfirmed secret, return it once."""
    secret = mfa_service.generate_totp_secret()
    mfa, _ = AdminMFA.objects.update_or_create(
        user=request.user,
        defaults={'secret': mfa_service.seal_secret(secret), 'confirmed_at': None,
                  'last_used_at': None, 'recovery_codes': []},
    )
    AuditEvent.objects.create(
        tenant_id=_tenant_id(request), user=request.user, action='mfa.enroll',
        object_id=str(mfa.pk), detail={'model': 'adminmfa'},
    )
    return Response({'secret': secret, 'otpauth_url': otpauth_url(secret, request.user.username)})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def mfa_confirm(request):
    code = _code(request)
    mfa = AdminMFA.objects.select_for_update().filter(user=request.user).first()
    if mfa is None:
        raise ValidationError('Enroll first.')
    if mfa.confirmed_at is not None:
        raise ValidationError('MFA is already confirmed.')
    accepted = mfa_service.verify_totp(mfa_service.open_secret(mfa.secret), code)
    if accepted is None:
        raise ValidationError({'code': 'Invalid code.'})
    mfa.confirmed_at = timezone.now()
    mfa.last_used_at = mfa_service.step_start(accepted)
    codes = mfa_service.generate_recovery_codes()
    mfa.recovery_codes = [mfa_service.hash_recovery_code(c) for c in codes]
    mfa.save(update_fields=['confirmed_at', 'last_used_at', 'recovery_codes'])
    AuditEvent.objects.create(
        tenant_id=_tenant_id(request), user=request.user, action='mfa.confirm',
        object_id=str(mfa.pk), detail={'model': 'adminmfa'},
    )
    # Plain codes are returned once; only hashes are stored.
    return Response({'confirmed': True, 'recovery_codes': codes})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def mfa_verify(request):
    code = _code(request)
    mfa = AdminMFA.objects.select_for_update().filter(user=request.user).first()
    if mfa is None or mfa.confirmed_at is None:
        raise ValidationError('MFA is not enabled.')
    accepted = mfa_service.verify_totp(mfa_service.open_secret(mfa.secret), code, last_used_at=mfa.last_used_at)
    if accepted is None:
        raise ValidationError({'code': 'Invalid code.'})
    mfa.last_used_at = mfa_service.step_start(accepted)
    mfa.save(update_fields=['last_used_at'])
    return Response({'verified': True})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def mfa_recovery(request):
    code = _code(request)
    mfa = AdminMFA.objects.select_for_update().filter(user=request.user).first()
    if mfa is None or mfa.confirmed_at is None:
        raise ValidationError('MFA is not enabled.')
    if not mfa_service.use_recovery_code(mfa, code):
        raise ValidationError({'code': 'Invalid recovery code.'})
    mfa.last_used_at = timezone.now()
    mfa.save(update_fields=['last_used_at'])
    return Response({'verified': True})


@api_view(['GET', 'DELETE'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def mfa_root(request):
    mfa = AdminMFA.objects.select_for_update().filter(user=request.user).first()
    if request.method == 'GET':
        return Response(_payload(mfa) if mfa else {'confirmed': False, 'recovery_codes_remaining': 0, 'last_used_at': None})
    if mfa is None:
        return Response(status=204)
    if mfa.confirmed_at is not None:
        # Removing a confirmed factor requires a current code.
        code = _code(request)
        accepted = mfa_service.verify_totp(mfa_service.open_secret(mfa.secret), code, last_used_at=mfa.last_used_at)
        if accepted is None and not mfa_service.use_recovery_code(mfa, code):
            raise ValidationError({'code': 'A valid code or recovery code is required.'})
    mfa.delete()
    AuditEvent.objects.create(
        tenant_id=_tenant_id(request), user=request.user, action='mfa.remove',
        object_id=str(mfa.pk), detail={'model': 'adminmfa'},
    )
    return Response(status=204)


def _code(request):
    if not isinstance(request.data, dict):
        raise ValidationError('Expected an object.')
    return request.data.get('code')


def _tenant_id(request):
    try:
        return organization_member(request).tenant_id
    except Exception:
        return ''
