"""Research panel management and opt-in via a private member credential."""
import secrets

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent
from app.surveys.panel_models import PanelMember
from app.surveys.services import panel
from app.surveys.services.invite_codes import token_digest
from .access import allowed_surveys, require_org_permission, require_permission


def manager(request):
    require_org_permission(request, 'view_identity')
    return require_org_permission(request, 'manage_members').tenant_id


def audit(request, obj, action, **detail):
    AuditEvent.objects.create(tenant_id=obj.tenant_id, object_id=str(obj.pk),
                              user=request.user if request.user.is_authenticated else None,
                              action='panel.' + action, detail=detail)


def body(request):
    if not isinstance(request.data, dict):
        raise ValidationError('Expected object.')
    return request.data


def private(data, status=200):
    return Response(data, status=status, headers={'Cache-Control': 'no-store'})


@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def members(request):
    tenant = manager(request)
    if request.method == 'GET':
        after = serializers.IntegerField(min_value=0, max_value=2**63-1).run_validation(
            request.query_params.get('after', 0))
        rows = PanelMember.objects.filter(tenant_id=tenant, pk__gt=after).order_by('pk')
        return private(list(rows.values('id', 'email', 'consented_at', 'opted_out_at', 'suspended')[:100]))
    data = body(request)
    email = serializers.EmailField(max_length=254).run_validation(data.get('email')).lower()
    version = serializers.CharField(max_length=100).run_validation(data.get('consent_version'))
    token = secrets.token_urlsafe(32)
    try:
        with transaction.atomic():
            member = PanelMember.objects.create(tenant_id=tenant, email=email, consent_version=version,
                                                token_digest=token_digest(token))
    except IntegrityError:
        raise ValidationError('Member already registered.') from None
    audit(request, member, 'invite')
    return private({'id': member.pk, 'member_token': token}, 201)


@api_view(['POST'])
@permission_classes([AllowAny])
@transaction.atomic
def self_service(request):
    data = body(request)
    raw = data.get('member_token')
    if not isinstance(raw, str) or not 1 <= len(raw) <= 128:
        raise ValidationError('Invalid credential.')
    member = get_object_or_404(PanelMember.objects.select_for_update(),
                               token_digest=token_digest(raw), opted_out_at=None)
    action = data.get('action')
    if action == 'opt_out':
        member.opted_out_at = timezone.now()
        member.profile = {}
        panel.suspend_links(member)
    elif action == 'join' and not member.consented_at and not member.suspended:
        if data.get('consent') is not True or data.get('consent_version') != member.consent_version:
            raise ValidationError('Explicit consent to the current version is required.')
        member.consented_at = timezone.now()
        member.profile = panel.attributes(data.get('profile', {}))
    elif action == 'profile' and panel.eligible(member):
        member.profile = panel.attributes(data.get('profile'))
    else:
        raise ValidationError('Action unavailable.')
    member.save()
    audit(request, member, action, consent_version=member.consent_version)
    return private({'active': panel.eligible(member)})


@api_view(['GET', 'PATCH'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def detail(request, member_id):
    tenant = manager(request)
    member = get_object_or_404(PanelMember.objects.select_for_update(), tenant_id=tenant,
                               pk=panel.identifier(member_id))
    if request.method == 'PATCH':
        data = body(request)
        if type(data.get('suspended')) is not bool or member.opted_out_at:
            raise ValidationError('Provide suspended state for a current member.')
        reason = serializers.CharField(max_length=255).run_validation(data.get('reason'))
        member.suspended = data['suspended']
        member.save(update_fields=['suspended'])
        if member.suspended:
            panel.suspend_links(member)
        audit(request, member, 'suspension', suspended=member.suspended, reason=reason)
    result = panel.details(member)
    visible = allowed_surveys(request)
    result['history'] = list(member.invitations.filter(participant__survey__in=visible).order_by(
        '-id').values('id', 'stratum', 'participant__survey_id', 'participant__invited_at',
                      'participant__started_at', 'participant__completed_at', 'participant__revoked_at'))
    return private(result)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def points(request, member_id):
    member = get_object_or_404(PanelMember.objects.select_for_update(), tenant_id=manager(request),
                               pk=panel.identifier(member_id))
    entry = panel.account(member, body(request))
    audit(request, member, 'points', entry_id=entry.pk, amount=entry.amount)
    return private({'id': entry.pk, 'amount': entry.amount}, 201)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def sample(request, survey_id):
    manager(request)
    survey = get_object_or_404(allowed_surveys(request, True).select_for_update(),
                               pk=panel.identifier(survey_id))
    require_permission(request, 'view_identity', survey)
    require_permission(request, 'view_invitations', survey)
    data = body(request)
    preview = data.get('preview', True)
    if type(preview) is not bool:
        raise ValidationError('Invalid preview flag.')
    try:
        with transaction.atomic():
            result = panel.select_sample(survey, data.get('screen', {}), data.get('field'),
                                         data.get('quotas'), preview)
    except IntegrityError:
        raise ValidationError('Invitation conflict. Refresh the preview.') from None
    if not preview:
        audit(request, survey, 'sample', count=len(result['invitations']))
    return private(result)


urlpatterns = [
    path('members/', members),
    path('members/<int:member_id>/', detail),
    path('members/<int:member_id>/points/', points),
    path('self/', self_service),
    path('surveys/<int:survey_id>/sample/', sample),
]
