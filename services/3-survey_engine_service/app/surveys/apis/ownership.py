"""HTTP layer for audited owner assignment (A1-3).

Permission choice (documented per the story): owner assignment is an
organization-admin operation — the same ``manage_members`` gate as member
management — because it rewrites who a survey belongs to across the whole
tenant, not just one space. An explicit space move additionally requires
``manage_space`` for organization admins; non-admins holding the
``manage_members`` override may only assign within spaces they can already
manage (the ``SurveyViewSet.move`` destination check). Preview expiry is
answered with 410 Gone; a *changed* survey between preview and commit is
409 with the expected and current versions.
"""
from uuid import uuid4

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.models import AuditEvent, Membership, Survey
from app.surveys.services import ownership
from .access import allowed_spaces, permissions_for, require_org_permission
from .serializers import SurveySerializer

MAX_ID = 2 ** 63


def require_ownership_admin(request):
    return require_org_permission(request, 'manage_members')


def _positive_int(value):
    return type(value) is int and 0 < value < MAX_ID


def parse_transfer(request, require_version=False):
    """Validate the shared preview/commit body:
    ``{owner: {user_id}, space?: {id} | null, reason, version?}``."""
    data = request.data
    if not isinstance(data, dict):
        raise ValidationError('Expected an object.')
    owner = data.get('owner')
    if not isinstance(owner, dict) or not _positive_int(owner.get('user_id')):
        raise ValidationError({'owner': 'Provide owner as {"user_id": <id>}.'})
    space_supplied = 'space' in data
    space_value = data.get('space')
    if space_supplied and space_value is not None and (
            not isinstance(space_value, dict) or not _positive_int(space_value.get('id'))):
        raise ValidationError({'space': 'Provide space as {"id": <id>} or null.'})
    reason = data.get('reason')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise ValidationError({'reason': 'Provide a reason of 1 to 500 characters.'})
    version = None
    if require_version:
        version = data.get('version')
        if not isinstance(version, str) or len(version) != 64 or any(
                char not in '0123456789abcdef' for char in version):
            raise ValidationError({'version': 'Provide the version returned by the preview.'})
    return {
        'version': version,
        'owner_id': owner['user_id'],
        'space_supplied': space_supplied,
        'space_id': space_value.get('id') if space_value is not None else None,
        'reason': reason.strip(),
    }


def parse_transfer_query(request):
    """GET variant of the preview body: ``?owner=<id>&space=<id>|personal&reason``."""
    params = request.query_params
    owner = params.get('owner')
    if owner is None or not owner.isdigit() or not 0 < int(owner) < MAX_ID:
        raise ValidationError({'owner': 'Provide owner as the user id.'})
    space_supplied = 'space' in params
    raw_space = params.get('space')
    space_id = None
    if space_supplied and raw_space != 'personal':
        if not raw_space or not raw_space.isdigit() or not 0 < int(raw_space) < MAX_ID:
            raise ValidationError({'space': 'Provide the space id or "personal".'})
        space_id = int(raw_space)
    reason = params.get('reason')
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise ValidationError({'reason': 'Provide a reason of 1 to 500 characters.'})
    return {
        'version': None,
        'owner_id': int(owner),
        'space_supplied': space_supplied,
        'space_id': space_id,
        'reason': reason.strip(),
    }


def resolve_owner(tenant_id, user_id):
    """The candidate must be an active member of the same tenant."""
    membership = (Membership.objects.filter(tenant_id=tenant_id, user_id=user_id)
                  .select_related('user').first())
    if membership is None:
        raise PermissionDenied(
            'The new owner must be an active member of this organization; '
            'cross-organization transfer is rejected.')
    return membership


def resolve_target_space(request, member, body, current_space, lock=False):
    """Target space for the assignment.

    Omitted → keep the current space. Explicit null / "personal" → personal.
    An explicit space reuses the ``SurveyViewSet.move`` destination check:
    organization admins must hold ``manage_space``; everyone else is limited
    to the spaces they can already manage.
    """
    if not body['space_supplied']:
        return current_space
    if body['space_id'] is None:
        return None
    if member.role == 'admin' and 'manage_space' not in permissions_for(member):
        raise PermissionDenied('Moving this survey requires the manage_space permission.')
    spaces = allowed_spaces(request, True)
    if lock:
        spaces = spaces.select_for_update()
    space = spaces.filter(pk=body['space_id']).first()
    if space is None:
        raise ValidationError({'space': 'Invalid space.'})
    return space


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def unowned_list(request):
    member = require_ownership_admin(request)
    search = (request.query_params.get('search') or '').strip()
    if len(search) > 320:
        raise ValidationError({'search': 'Search text is limited to 320 characters.'})
    try:
        page = int(request.query_params.get('page', 1))
    except (TypeError, ValueError):
        page = 0
    if page < 1:
        raise ValidationError({'page': 'Provide a page number of 1 or more.'})
    return Response(ownership.unowned_page(member.tenant_id, search, page))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def candidates(request, pk):
    member = require_ownership_admin(request)
    survey = get_object_or_404(Survey.objects.filter(tenant_id=member.tenant_id), pk=pk)
    return Response(ownership.owner_candidates(survey))


@api_view(['POST', 'GET'])
@permission_classes([IsAuthenticated])
def preview(request, pk):
    member = require_ownership_admin(request)
    survey = get_object_or_404(Survey.objects.filter(tenant_id=member.tenant_id), pk=pk)
    body = parse_transfer_query(request) if request.method == 'GET' else parse_transfer(request)
    owner = resolve_owner(member.tenant_id, body['owner_id'])
    target_space = resolve_target_space(request, member, body, survey.space)
    payload = ownership.compute_preview(survey, owner, target_space)
    ownership.register_preview(
        survey.pk, payload['version'], ownership.canonical_state(survey, owner, target_space), request.user)
    return Response(payload)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def commit(request, pk):
    """Apply a previewed assignment under the survey row lock."""
    member = require_ownership_admin(request)
    survey = get_object_or_404(
        Survey.objects.filter(tenant_id=member.tenant_id).select_for_update(), pk=pk)
    body = parse_transfer(request, require_version=True)
    owner = resolve_owner(member.tenant_id, body['owner_id'])
    target_space = resolve_target_space(request, member, body, survey.space, lock=True)
    state = ownership.canonical_state(survey, owner, target_space)
    current_version = ownership.version_hash(state)
    if current_version != body['version']:
        prior = ownership.preview_state(survey.pk, body['version'], request.user)
        return Response({
            'code': 'ownership_changed',
            'detail': ('The survey owner, space or the candidate access changed '
                       'since the preview. Preview again and confirm the new version.'),
            'expected_version': body['version'],
            'current_version': current_version,
            'changed': ownership.diff_dimensions(prior, state) if prior is not None
                       else ['owner', 'space', 'access'],
        }, status=409)
    if ownership.preview_state(survey.pk, body['version'], request.user) is None:
        return Response({
            'code': 'preview_expired',
            'detail': 'This preview expired or was never issued. Preview again.',
        }, status=410)
    previous_owner_id, previous_space_id = survey.created_by_id, survey.space_id
    ownership.apply_assignment(survey, owner, target_space, body['space_supplied'])
    AuditEvent.objects.create(
        tenant_id=member.tenant_id,
        user=request.user,
        action='assign.survey_owner',
        object_id=str(survey.pk),
        detail={
            'model': 'survey',
            'survey_id': survey.pk,
            'previous_owner_id': previous_owner_id,
            'new_owner_id': str(owner.user_id),
            'previous_space_id': previous_space_id,
            'new_space_id': survey.space_id,
            'reason': body['reason'],
            'version': body['version'],
            'request_id': str(uuid4()),
        },
    )
    return Response(SurveySerializer(survey, context={'request': request}).data)
