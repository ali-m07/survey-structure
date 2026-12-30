from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db.models import F, Q, Value
from app.surveys.models import Membership, AuditEvent, Space, SpaceMembership, Survey

def organization_member(request, write=False):
    memberships = Membership.objects.filter(user=request.user)
    selected = request.headers.get('X-Tenant-ID') or request.query_params.get('tenant_id')
    member = memberships.filter(tenant_id=selected).first() if selected else memberships.order_by('id').first()
    if not member:
        raise PermissionDenied('No membership in this organization.')
    if write and member.role == 'viewer':
        raise PermissionDenied('This role is read only.')
    return member


def tenant(request, write=False):
    return organization_member(request, write).tenant_id


def _space_scope(member, write):
    spaces = Space.objects.filter(tenant_id=member.tenant_id)
    if member.role == 'admin':
        return spaces.annotate(role=Value('admin'))
    spaces = spaces.filter(grants__membership=member)
    role = Value('viewer') if member.role == 'viewer' else F('grants__role')
    spaces = spaces.annotate(role=role)
    return spaces.filter(role__in=('editor', 'admin')) if write else spaces


def allowed_spaces(request, write=False):
    return _space_scope(organization_member(request, write), write)


def allowed_surveys(request, write=False):
    member = organization_member(request, write)
    surveys = Survey.objects.filter(tenant_id=member.tenant_id)
    if member.role == "admin":
        return surveys
    personal = Q(space__isnull=True, created_by_id=str(member.user_id))
    return surveys.filter(personal | Q(space__in=_space_scope(member, write)))


def editable(survey):
    if survey.status != 'draft':
        raise ValidationError('Published structures are immutable. Duplicate the survey to edit it.')

def audit(request, verb, obj):
    survey = obj if obj._meta.model_name=='survey' else getattr(obj,'survey',None) or (obj.section.survey if hasattr(obj,'section') else None)
    AuditEvent.objects.create(tenant_id=tenant(request), user=request.user, action=verb, object_id=str(obj.pk),detail={'model':obj._meta.model_name,'survey_id':survey.id if survey else None})

# --- Explicit per-membership permissions (A1-1 / A1-2) -------------------
PERMISSIONS = (
    'manage_space', 'manage_members', 'edit_surveys', 'publish_surveys',
    'view_invitations', 'view_analytics', 'view_responses', 'view_identity',
    'export', 'manage_integrations',
)
ORG_ROLE_DEFAULTS = {
    'admin': frozenset(PERMISSIONS),
    'editor': frozenset(PERMISSIONS) - {'manage_space', 'manage_members', 'manage_integrations'},
    'viewer': frozenset({'view_analytics', 'view_responses', 'export'}),
}
SPACE_ROLE_DEFAULTS = {
    'admin': frozenset(PERMISSIONS),
    'editor': frozenset({
        'edit_surveys', 'publish_surveys', 'view_invitations', 'view_analytics',
        'view_responses', 'view_identity', 'export',
    }),
    'viewer': frozenset({'view_analytics', 'view_responses', 'export'}),
}


def validate_permissions(value):
    """Validate a permission override map: known keys mapped to booleans."""
    if not isinstance(value, dict):
        raise ValidationError({'permissions': 'Provide an object of permission overrides.'})
    for key, flag in value.items():
        if key not in PERMISSIONS:
            raise ValidationError({'permissions': {'key': f'Unknown permission: {key}'}})
        if not isinstance(flag, bool):
            raise ValidationError({'permissions': {key: 'Permissions must be true or false.'}})
    return dict(value)


def _apply_overrides(defaults, overrides):
    result = set(defaults)
    if isinstance(overrides, dict):
        for key, flag in overrides.items():
            if key in PERMISSIONS and isinstance(flag, bool):
                if flag:
                    result.add(key)
                else:
                    result.discard(key)
    return result


def permissions_for(membership, space=None):
    """Effective permission keys for a membership, optionally narrowed to a space.

    Organization defaults are overridden by ``membership.permissions``. For a
    space-scoped survey a non-admin organization member must hold a space grant;
    the space role defaults (overridden by ``space_membership.permissions``) are
    intersected with the organization permissions, so a space override can only
    narrow what the organization role allows. Organization admins keep the full
    space role as in ``_space_scope``.
    """
    org_effective = _apply_overrides(ORG_ROLE_DEFAULTS.get(membership.role, ()), membership.permissions)
    if space is None or membership.role == 'admin':
        return org_effective
    grant = SpaceMembership.objects.filter(space=space, membership=membership).first()
    if grant is None:
        return set()
    space_role = 'viewer' if membership.role == 'viewer' else grant.role
    space_effective = _apply_overrides(SPACE_ROLE_DEFAULTS.get(space_role, ()), grant.permissions)
    return org_effective & space_effective


def narrow_space_permissions(membership, overrides):
    """Drop space override grants that the organization role cannot hold."""
    validated = validate_permissions(overrides)
    org_effective = permissions_for(membership)
    return {key: flag for key, flag in validated.items() if flag is False or key in org_effective}


def _survey_space(survey):
    return survey.space if survey is not None and survey.space_id else None


def has_permission(request, key, survey=None):
    if key not in PERMISSIONS:
        return False
    member = organization_member(request)
    if survey is not None and survey.tenant_id != member.tenant_id:
        return False
    return key in permissions_for(member, _survey_space(survey))


def require_permission(request, key, survey=None):
    if not has_permission(request, key, survey):
        raise PermissionDenied('You do not have permission to perform this action.')


def require_org_permission(request, key):
    member = organization_member(request)
    if key not in PERMISSIONS or key not in permissions_for(member):
        raise PermissionDenied('You do not have permission to perform this action.')
    return member
